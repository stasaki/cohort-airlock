"""Offline protocol checks. No credentials, inference or provider requests required."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "runner/lab.sh"
sys.path.insert(0, str(ROOT / "method-sdk"))
from audit import dynamic, qualification as q, reviews, score
sys.path.pop(0)


def fits():
    first = ["0.1.0\t1\teffect,statistic,p\t4.4.2", "1\treference\t0\t1\t0.9",
             "1\treference_effect\t0.5\t2\t0.001"]
    rows = first.copy()
    for i in range(1, 1001):
        rows.extend([f"1\tnull{i}\t0\t1\t{(i - 0.5) / 1000}", f"1\teffect{i}\t0.5\t2\t0.001"])
    return "\n".join(first), "\n".join(rows)


def test_host_scoring():
    reference, result = fits()
    assert score.score("spearman", reference, result)["passed"]
    for bad in [result + "\npass", result.replace("null3", "null4"), result[:-100],
                result.replace("0.001", "NaN"), result.replace("0.001", "-1")]:
        with pytest.raises(ValueError):
            score.score("spearman", reference, bad)
    for bad, check in [(result.replace("reference\t0", "reference\t1"), "reference"),
                       (result.replace("0.5\t2", "0.7\t2"), "bias"),
                       (result.replace("0.001", "0.8"), "power")]:
        verdict = score.score("spearman", reference, bad)
        assert not verdict["passed"] and not verdict["results"][0]["checks"][check]
    checks = score.metrics([{"p": 1}] * 1000, [{"effect": .5, "p": .8, "se": .1}] * 1000, .5)["checks"]
    assert not any(checks[k] for k in ("uniformity", "type_i", "power", "coverage"))


@pytest.mark.parametrize("impl,models", [
    ([], ["gpt-a", "gemini-b"]), (["human", "claude"], ["gpt-a", "gemini-b"]),
    (["human"], ["gpt-a", "gpt-b"]), (["claude"], ["claude-a", "gemini-b"]),
    (["human"], ["gpt-a"]), (["gpt"], ["gemini-a", "other-b"]),
    (["human"], ["gemini-latest", "claude-a"]),
])
def test_refuse_unverified_independence(impl, models):
    with pytest.raises(ValueError):
        reviews.select(impl, models)


def verdict(revision):
    return {"revision": revision, "verdict": "pass", "limitations": [], "findings": [],
            "assessments": {k: {"verdict": "pass", "evidence": "fixture only"} for k in reviews.CATEGORIES}}


def test_response_validation():
    ok = verdict("abc")
    assert reviews.validate(json.dumps(ok), "abc") == ok
    for bad in [dict(ok, revision="other"), dict(ok, findings=["blocking"]), dict(ok, assessments={}),
                dict(ok, verdict=True), dict(ok, extra=1)]:
        with pytest.raises(ValueError):
            reviews.validate(json.dumps(bad), "abc")
    with pytest.raises(ValueError):
        reviews.validate('{"verdict":"fail",' + json.dumps(ok)[1:], "abc")
    ok["assessments"]["statistics"]["verdict"] = "fail"
    with pytest.raises(ValueError):
        reviews.validate(json.dumps(ok), "abc")


@pytest.fixture
def draft(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LAB_ENV", str(tmp_path / "unavailable"))
    for _, _, key, _ in reviews.PROVIDERS.values():
        monkeypatch.setenv(key, "dummy-credential")
    subprocess.run([LAB, "method", "new", "spearman"], check=True)
    folder = tmp_path / "method-drafts" / "spearman"
    (folder / "secret.csv").write_text("private-fixture")
    (folder / "example.R").write_text("private-fixture")
    args = SimpleNamespace(name="spearman", action="audit", profile=None, implemented_by=["gpt"],
                           reviewer=["claude-test", "gemini-test"], send_for_review=True)
    monkeypatch.setattr(q, "image_id", lambda: "a" * 64)
    reference, observations = fits()

    def execute(image, files, *params, timeout=240):
        assert image == "a" * 64
        if "generate.R" in params:
            assert set(files) == {"generate.R", "reviewer.R", "sdk.R", "manifest.yaml"}
            assert timeout == 45
            if files["reviewer.R"] == b"no-op":
                return ""
            return CASES
        if "evaluate.R" in params:
            assert set(files) == {"evaluate.R", "method.R", "sdk.R", "manifest.yaml", "cases.tsv"}
            assert b"positive" not in files["cases.tsv"] and timeout == 45
            return OBSERVATIONS
        if "reference" in params:
            assert "method.R" not in files
            return reference
        if "candidate" in params:
            assert "tests/test.R" not in files
            return observations
        return "PASS synthetic fit\nPASS tests/test.R \n"

    monkeypatch.setattr(q, "execute", execute)
    monkeypatch.setattr(reviews, "post", lambda *args: pytest.fail("unexpected HTTP request"))
    return args, folder


def report():
    path, = Path("method-audits").glob("*/*/report.json")
    assert "dummy-credential" not in path.read_text()
    return json.loads(path.read_text())


CASES = ("positive\t1\teffect\t0.98\t1\t1,2,3,4\t1,2,3,4\n"
         "flat\t1\tinsufficient\t0\t0\t1,2,3,4\t1,1,1,1\n")
OBSERVATIONS = "1\teffect=1\tstatistic=0\tp=0\n2\tinsufficient\n"


def proposal(revision, tag):
    return {"revision": revision, "purpose": f"check signs and constants {tag}",
            "code": f"""# {tag}
probe("positive", list(x = 1:4, y = 1:4), "effect", 0.98, 1)
probe("flat", list(x = 1:4, y = rep(1, 4)), "insufficient")"""}


def decision(evidence):
    return {**verdict(evidence["revision"]), "execution_sha256": evidence["execution_sha256"],
            "interpretation": "positive sign confirmed and flat case rejected"}


@pytest.mark.parametrize("issue", [
    "none", "fail", "model", "timeout", "edit", "malformed", "missing_plan", "no-op",
    "stale", "missing_interpretation", "follow_up", "limit", "execution_failure", "assertion",
])
def test_two_independent_reviews(draft, monkeypatch, issue):
    args, folder = draft
    calls = {"claude": [], "gemini": []}
    original = q.execute

    def execute(image, files, *params, **kwargs):
        if "evaluate.R" in params:
            if issue == "execution_failure":
                raise q.AuditError("failed to run test")
            if issue == "assertion":
                return OBSERVATIONS.replace("effect=1", "effect=0")
        return original(image, files, *params, **kwargs)
    monkeypatch.setattr(q, "execute", execute)

    def mock(host, path, headers, body):
        first = host == "api.anthropic.com"
        family = "claude" if first else "gemini"
        data = body["messages"][0]["content"] if first else body["contents"][0]["parts"][0]["text"]
        calls[family].append(data)
        evidence = json.loads(data)
        revision = evidence["revision"]
        if "challenges" not in evidence:
            result = proposal(revision, family)
            if first and issue == "missing_plan":
                result = verdict(revision)
            if first and issue == "no-op":
                result["code"] = "no-op"
        else:
            assert all(family in test["code"] for test in evidence["challenges"])
            assert evidence["challenges"][0]["checks"][0]["observed"]["effect"] == (0 if issue == "assertion" else 1)
            result = decision(evidence)
            if first:
                result["limitations"] = ["first review only"]
                if issue == "fail":
                    result.update(verdict="fail", findings=["sample finding"])
                if issue == "timeout":
                    raise TimeoutError("dummy-credential")
                if issue == "edit":
                    (folder / "method.R").write_text("changed")
                if issue == "stale":
                    result["execution_sha256"] = "previous"
                if issue == "missing_interpretation":
                    del result["interpretation"]
                if issue == "limit" or (issue == "follow_up" and evidence["follow_up_allowed"]):
                    result = {"revision": revision, "execution_sha256": evidence["execution_sha256"],
                              "follow_up": proposal(revision, family + "-second")}
        if first:
            return {"model": "claude-test", "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": json.dumps(result)}]}
        assert host == "generativelanguage.googleapis.com"
        text = "no JSON" if issue == "malformed" else json.dumps(result)
        actual = "gemini-other" if issue == "model" and "challenges" in evidence else "gemini-test"
        return {"modelVersion": actual, "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}

    monkeypatch.setattr(reviews, "post", mock)
    success = issue in ("none", "follow_up")
    if success:
        q.run(args, folder)
    else:
        with pytest.raises(ValueError):
            q.run(args, folder)
    record = report()
    assert record["status"] == ("pending_human_review" if success else "failed")
    assert calls["claude"][0] == calls["gemini"][0]
    assert all(s not in data for data in calls["gemini"]
               for s in ("dummy-credential", "private-fixture", "first review only", "# claude"))
    assert len(record["reviews"]) == 2
    assert all(r["revision"] == record["revision"] for r in record["reviews"])
    first = record["reviews"][0]
    if issue == "fail":
        assert first["review"]["findings"] == ["sample finding"]
    if issue in ("follow_up", "limit"):
        assert len(first["challenges"]) == 2 and len(first["calls"]) == 3
    if success:
        assert first["challenges"][0]["code"] == proposal(record["revision"], "claude")["code"]
        assert first["execution_sha256"] == q.digest(q.encode(first["challenges"]))
        for reviewer in record["reviews"]:
            for challenge in reviewer["challenges"]:
                saved, = Path("method-audits").glob("*/*/" + challenge["file"])
                assert saved.read_bytes() == challenge["code"].encode()
                assert q.digest(saved.read_bytes()) == challenge["code_sha256"]
    if issue == "assertion":
        assert first["review"]["verdict"] == "pass" and first["status"] == "fail"


@pytest.mark.parametrize("bad", ["", "PASS", CASES.splitlines()[0], CASES * 2, CASES.replace("0.98", "NaN"),
                                 CASES.replace("flat", "positive"), CASES.replace("1,1,1,1", "1,1"),
                                 CASES.replace("1,2,3,4", "1,2,3,foo"), CASES.replace("effect", "private")])
def test_challenge_protocol_rejects_invalid_inputs(bad):
    with pytest.raises(ValueError):
        dynamic.cases(bad, 1)


def test_distinct_datasets_required_even_across_options():
    repeated = CASES.replace("flat\t1", "flat\t2").replace("1,1,1,1", "1.0,2.0,3.0,4.0")
    with pytest.raises(ValueError, match="distinct cases"):
        dynamic.cases(repeated, 2)


@pytest.mark.parametrize("bad", ["", "PASS", OBSERVATIONS + "untrusted", OBSERVATIONS.replace("effect", "payload"),
                                 OBSERVATIONS.replace("effect=1", "effect=NaN"), OBSERVATIONS.replace("p=0", "p=2")])
def test_challenge_protocol_rejects_invalid_results(bad):
    checks, _ = dynamic.cases(CASES, 1)
    with pytest.raises(ValueError):
        dynamic.compare(checks, bad, ["effect", "statistic", "p"])


def test_openai_no_tools(monkeypatch):
    def mock(host, path, headers, body):
        assert host == "api.openai.com" and not body["store"] and body["tools"] == []
        return {"status": "completed", "model": "gpt-test",
                "output": [{"type": "message", "content": [{"type": "output_text", "text": "answer"}]}]}
    monkeypatch.setattr(reviews, "post", mock)
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-credential")
    r = reviews.select(["human"], ["gpt-test", "claude-test"])[0]
    assert reviews.request(r, "prompt", "evidence") == ("gpt-test", "answer")


def test_statistical_failure_prevents_submission_and_preserves_history(draft, monkeypatch):
    args, folder = draft
    monkeypatch.setattr(q, "execute", lambda *a: "PASS")
    for _ in range(2):
        with pytest.raises(ValueError):
            q.run(args, folder)
    paths = list(Path("method-audits").glob("*/*/report.json"))
    assert len(paths) == 2
    for path in paths:
        r = json.loads(path.read_text())
        assert r["status"] == "failed" and r["reviews"] == []


def test_cli_requires_deliberate_submission(tmp_path):
    proc = subprocess.run([LAB, "method", "audit", "spearman", "--implemented-by", "gpt",
                           "--reviewer", "claude-test", "--reviewer", "gemini-test"],
                          cwd=tmp_path, text=True, capture_output=True)
    assert proc.returncode == 2 and "--send-for-review" in proc.stderr
    assert not (tmp_path / "method-audits").exists()


@pytest.mark.skipif(os.getenv("AIRLOCK_TEST_METHOD_PODMAN") != "1", reason="opt-in statistical simulation")
@pytest.mark.parametrize("name", q.PROFILES)
def test_real_qualification(name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run([LAB, "method", "new", name], check=True)
    subprocess.run([LAB, "method", "qualify", name], check=True)
    result = report()
    assert result["status"] == "statistics_passed" and not result["reviews"]
    assert result["statistics"]["simulations_per_scenario"] == 1000


def test_missing_key_stops_before_submission(draft, monkeypatch):
    args, folder = draft
    monkeypatch.delenv("GEMINI_API_KEY")
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        q.run(args, folder)
    assert report()["stage"] == "reviewer_selection"


@pytest.mark.skipif(os.getenv("AIRLOCK_TEST_METHOD_PODMAN") != "1", reason="opt-in statistical simulation")
def test_corrupted_method_passes_smoke_test_but_fails_statistics(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run([LAB, "method", "new", "spearman"], check=True)
    source = tmp_path / "method-drafts/spearman/method.R"
    # Scaling p preserves the template's inequalities and looks valid to the SDK.
    source.write_text(source.read_text().replace("p = fit$p.value", "p = fit$p.value / 2"))
    proc = subprocess.run([LAB, "method", "qualify", "spearman"], capture_output=True, text=True)
    assert proc.returncode != 0
    result = report()
    assert result["status"] == "failed" and result["draft_tests"]["passed"]
    assert not result["statistics"]["passed"] and not result["reviews"]
    for row in result["statistics"]["results"]:
        assert not row["checks"]["uniformity"] and not row["checks"]["reference"]


@pytest.mark.skipif(os.getenv("AIRLOCK_TEST_METHOD_PODMAN") != "1", reason="opt-in Podman review")
def test_dynamic_round_trip(tmp_path, monkeypatch):
    """Real qualification and challenges, model responses only are mocked."""
    monkeypatch.chdir(tmp_path)
    for _, _, key, _ in reviews.PROVIDERS.values():
        monkeypatch.setenv(key, "dummy-credential")
    subprocess.run([LAB, "method", "new", "spearman"], check=True)
    args = SimpleNamespace(name="spearman", action="audit", profile=None, implemented_by=["gpt"],
                           reviewer=["claude-test", "gemini-test"], send_for_review=True)

    def mock(reviewer, prompt, evidence):
        data = json.loads(evidence)
        family = reviewer["family"]
        tests = data.get("challenges", [])
        if tests:
            assert tests[0]["checks"][0]["observed"]["effect"] == pytest.approx(1)
            assert tests[0]["checks"][1]["observed"] == {"status": "insufficient"}
            if family == "gemini" or len(tests) == 2:
                return reviewer["requested_model"], json.dumps(decision(data))
        plan = proposal(data["revision"], family)
        plan["code"] = '''
stopifnot(!any(file.exists(c("/data", "/state", "/projects", "method.R", "tests"))),
          !any(nzchar(Sys.getenv(c("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY")))),
          !any(grepl("eth", readLines("/proc/net/dev"))))
''' + plan["code"]
        if tests:
            plan["code"] = plan["code"].replace("1:4", "1:10").replace("rep(1, 4)", "rep(1, 10)")
            plan = {"revision": data["revision"], "execution_sha256": data["execution_sha256"], "follow_up": plan}
        return reviewer["requested_model"], json.dumps(plan)

    monkeypatch.setattr(reviews, "request", mock)
    q.run(args, tmp_path / "method-drafts/spearman")
    result = report()
    assert result["status"] == "pending_human_review"
    assert [len(r["challenges"]) for r in result["reviews"]] == [2, 1]
    assert result["reviews"][0]["challenges"][1]["checks"][0]["n"] == 10


@pytest.mark.skipif(os.getenv("AIRLOCK_TEST_METHOD_PODMAN") != "1", reason="opt-in Podman probes")
@pytest.mark.parametrize("name", q.PROFILES)
def test_generated_inputs_for_each_profile(name, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    subprocess.run([LAB, "method", "new", name], check=True)
    folder = tmp_path / "method-drafts" / name
    files = q.capture(folder, name)
    manifest = files["manifest.yaml"].decode()
    fields = manifest.split("outputs: [")[1].split("]")[0].split(", ")
    report = {"method": name, "image": q.image_id(),
              "statistics": {"results": [{}], "output_fields": fields}}
    harness = {key: (q.HERE / key).read_bytes() for key in ("generate.R", "evaluate.R")}
    status = "insufficient" if name in ("natural_spline", "spearman") else "rank_deficient"
    challenge = {"code": f'''
d <- synthetic_inputs(n = 400, seed = 732)
probe("fit", d, "{fields[0]}", 0, 10)
d$x[] <- 1
probe("constant", d, "{status}")
'''}
    dynamic.execute(report, files, challenge, harness, lambda: None)
    assert challenge["status"] == "pass"
    if name == "spearman":
        challenge["code"] = challenge["code"].replace("0, 10", "-1, -0.9")
        dynamic.execute(report, files, challenge, harness, lambda: None)
        assert challenge["status"] == "fail"
