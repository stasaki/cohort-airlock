"""Run a frozen snapshot through the test, reference, simulation and review stages."""

import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from sandbox import IMAGE, SDK, TEMPLATES, command, package, snapshot
from .score import score

HERE = Path(__file__).resolve().parent
REPORTS = Path("method-audits")
PROFILES = ("spearman", "robust_linear", "firth_logistic", "natural_spline", "mediation")


class AuditError(ValueError):
    """A diagnostic chosen by the runner, safe to keep in an audit report."""


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(content):
    return hashlib.sha256(content).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False).encode()


def add_review_arguments(parser):
    parser.add_argument("--implemented-by", nargs="+", required=True,
                        choices=["human", "gpt", "claude", "gemini"],
                        help="all model families used for the implementation, or human for human-only")
    parser.add_argument("--reviewer", action="append", required=True, metavar="MODEL",
                        help="an exact model ID, repeat twice for independent families")
    parser.add_argument("--send-for-review", action="store_true", required=True,
                        help="send the snapshot to both providers, run their R tests in isolated containers "
                             "and return each reviewer's own check results")


def image_id():
    value = subprocess.check_output(["podman", "image", "inspect", "-f", "{{.Id}}", IMAGE],
                                    text=True, timeout=30).strip().removeprefix("sha256:")
    if not re.fullmatch("[a-f0-9]{64}", value):
        raise AuditError("cannot pin the SDK image")
    return value


def execute(image, files, *args, timeout=240):
    # Author output is untrusted. Bound and parse the data channel, never include
    # console transcripts, environment variables or diagnostics in review requests.
    with tempfile.TemporaryFile() as stdin:
        stdin.write(package(files))
        stdin.seek(0)
        with subprocess.Popen(command(image, *args, timeout=timeout), stdin=stdin,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            data = proc.stdout.read(2_000_001)
            if len(data) > 2_000_000:
                proc.kill()
                raise AuditError("excessive container output")
            if proc.wait():
                raise AuditError(f"{args[0]} failed or exceeded {timeout} seconds")
    return data.decode("utf-8")


def qualify(report, files, image, save):
    name, profile = report["method"], report["profile"]
    fixtures = {k: files[k] for k in ("sdk.R", "simulate.R", "profile.yaml", "manifest.yaml")}
    tests = {k: v for k, v in files.items() if k not in ("simulate.R", "profile.yaml")}
    report["stage"] = "draft_tests"
    save()
    out = execute(image, tests, "sdk.R", "test", name)
    if not out.startswith("PASS synthetic fit") or any(
            "PASS " + key + " " not in out for key in files if key.startswith("tests/")):
        raise AuditError("incomplete draft tests")
    report["draft_tests"] = {"passed": True, "stdout_sha256": digest(out.encode())}
    report["stage"] = "reference"
    save()
    reference = execute(image, fixtures, "simulate.R", profile, "reference", name)
    report["stage"] = "simulation"
    save()
    candidate = execute(image, {**fixtures, "method.R": files["method.R"]},
                        "simulate.R", profile, "candidate", name)
    report["measurements_sha256"] = digest(candidate.encode())
    report["reference_sha256"] = digest(reference.encode())
    report["statistics"] = score(profile, reference, candidate)
    for row in report["statistics"]["results"]:
        failures = [k for k, ok in row["checks"].items() if not ok]
        print(f"Combination {row['combination']}: " + ("failed " + ", ".join(failures) if failures else "pass"))
    if not report["statistics"]["passed"]:
        raise AuditError("statistical checks failed")


def capture(folder, profile):
    files = snapshot(folder, "test")
    files["simulate.R"] = (HERE / "simulate.R").read_bytes()
    files["profile.yaml"] = (TEMPLATES / profile / "manifest.yaml").read_bytes()
    return files


def run(args, folder):
    profile = args.profile or args.name
    if profile not in PROFILES:
        raise AuditError("no statistical profile for this method; specify --profile for a matching estimand")
    if REPORTS.is_symlink() or (REPORTS / args.name).is_symlink():
        raise AuditError("audit output directories must not be symlinks")
    root = REPORTS / args.name
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    attempt = Path(tempfile.mkdtemp(prefix="run-", dir=root))
    path = attempt / "report.json"
    print(f"Audit report: {path}", flush=True)
    report = {"format": 1, "protocol": "statistical-v1", "method": args.name, "profile": profile,
              "started_at": now(), "status": "incomplete", "stage": "snapshot", "reviews": []}

    def save():
        tmp = attempt / "report.tmp"
        tmp.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")
        os.replace(tmp, path)

    save()
    try:
        if args.action == "audit":
            from . import reviews
            report["stage"] = "reviewer_selection"
            report["implementation_families_declared"] = args.implemented_by
            if not args.send_for_review:
                raise AuditError("explicit permission to send the snapshot is required")
            reviewers = reviews.select(args.implemented_by, args.reviewer)
            report["requested_reviewers"] = reviewers
            reviews.check_credentials(reviewers)
        report["stage"] = "snapshot"
        files = capture(folder, profile)
        report["files"] = {key: digest(value) for key, value in files.items()}
        report["runner"] = {key: digest((SDK / key).read_bytes()) for key in
                            ("cli.py", "sandbox.py", "audit/qualification.py", "audit/score.py")}
        report["stage"] = "runtime"
        image = report["image"] = image_id()
        report["revision"] = digest(encode({k: report[k] for k in
                                            ("method", "profile", "protocol", "files", "runner", "image")}))
        save()
        qualify(report, files, image, save)
        if args.action == "audit":
            report["stage"] = "independent_review"
            save()
            if capture(folder, profile) != files:
                raise AuditError("draft changed before review")
            reviews.run(report, files, reviewers, save, attempt)
        report["stage"] = "integrity"
        if capture(folder, profile) != files or image_id() != image:
            raise AuditError("draft or image changed during qualification")
        report["status"] = "pending_human_review" if args.action == "audit" else "statistics_passed"
        report["stage"] = "complete"
    except (ValueError, OSError, ArithmeticError, subprocess.SubprocessError) as exc:
        report["status"] = "failed"
        report["error"] = str(exc) if isinstance(exc, AuditError) else type(exc).__name__
        raise AuditError(f"{report['stage']} failed ({report['error']}). See {path}") from exc
    finally:
        report["finished_at"] = now()
        save()
    print(f"{report['status']} | no approval or production access granted")
