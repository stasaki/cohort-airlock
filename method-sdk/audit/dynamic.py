"""Run synthetic reviewer challenges without sharing code with the method under test."""

import math
import re
from pathlib import Path

from . import qualification as q

HERE = Path(__file__).resolve().parent
LIMIT = 8
STATUSES = {"insufficient", "rank_deficient", "nonconverged"}
FIELDS = {"effect", "se", "statistic", "df", "p"}


def plan(value, revision):
    if (not isinstance(value, dict) or set(value) != {"revision", "purpose", "code"}
            or value["revision"] != revision or not isinstance(value["purpose"], str)
            or not 0 < len(value["purpose"].strip()) <= 2000 or not isinstance(value["code"], str)
            or not value["code"].strip() or "\0" in value["code"] or len(value["code"].encode()) > 16_384):
        raise q.AuditError("invalid challenge plan")
    return value


def number(text):
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", text):
        raise q.AuditError("invalid challenge number")
    value = float(text)
    if not math.isfinite(value):
        raise q.AuditError("non-finite challenge number")
    return value


def cases(output, combinations):
    lines = output.splitlines()
    if not 2 <= len(lines) <= LIMIT:
        raise q.AuditError("expected 2 to 8 synthetic cases")
    checks, rows, labels, datasets = [], [], set(), set()
    for line in lines:
        parts = line.split("\t")
        if not 7 <= len(parts) <= 16:
            raise q.AuditError("invalid challenge columns")
        label, combination, field, lo, hi, *columns = parts
        if (not re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,39}", label) or label in labels
                or not re.fullmatch("[1-9][0-9]?", combination) or int(combination) > combinations
                or field not in FIELDS | STATUSES):
            raise q.AuditError("invalid challenge definition")
        labels.add(label)
        low, high = number(lo), number(hi)
        if low > high or (field in STATUSES and (low != 0 or high != 0)):
            raise q.AuditError("invalid expected interval")
        n = len(columns[0].split(","))
        if not 1 <= n <= 2000:
            raise q.AuditError("invalid sample size")
        dataset = []
        for column in columns:
            values = column.split(",")
            if len(values) != n:
                raise q.AuditError("mismatched vector lengths")
            dataset.append(tuple(number(value) for value in values))
        datasets.add(tuple(dataset))
        # Strip labels and assertions. The only content sent to evaluate.R is numeric.
        rows.append("\t".join([combination, *columns]))
        checks.append({"label": label, "combination": int(combination), "n": n, "field": field,
                       "lower": low, "upper": high})
    if len(datasets) < 2 or not any(c["field"] in FIELDS for c in checks):
        raise q.AuditError("need distinct cases and at least one numeric assertion")
    return checks, ("\n".join(rows) + "\n").encode()


def compare(checks, output, expected_fields):
    lines = output.splitlines()
    if len(lines) != len(checks):
        raise q.AuditError("incomplete challenge results")
    for i, (check, line) in enumerate(zip(checks, lines), 1):
        index, *items = line.split("\t")
        if index != str(i) or not items:
            raise q.AuditError("invalid challenge result")
        if len(items) == 1 and items[0] in STATUSES:
            check["observed"] = {"status": items[0]}
            check["passed"] = items[0] == check["field"]
            continue
        values = {}
        for item in items:
            key, _, text = item.partition("=")
            if key not in FIELDS or key in values:
                raise q.AuditError("unexpected output field")
            values[key] = number(text)
        if (set(values) != set(expected_fields) or not 0 <= values.get("p", 1) <= 1
                or values.get("se", 0) < 0 or values.get("df", 1) <= 0):
            raise q.AuditError("invalid aggregate output")
        check["observed"] = values
        v = values.get(check["field"])
        check["passed"] = v is not None and check["lower"] <= v <= check["upper"]
    return all(c["passed"] for c in checks)


def execute(report, files, challenge, harness, save):
    common = {k: files[k] for k in ("sdk.R", "manifest.yaml")}
    challenge.update(started_at=q.now(), status="generating")
    save()
    try:
        generated = q.execute(report["image"], {**common, "generate.R": harness["generate.R"],
                              "reviewer.R": challenge["code"].encode()}, "generate.R", report["method"],
                              timeout=45)
        checks, data = cases(generated, len(report["statistics"]["results"]))
        challenge.update(status="evaluating", cases_sha256=q.digest(data), checks=checks)
        save()
        output = q.execute(report["image"], {**common, "evaluate.R": harness["evaluate.R"],
                           "method.R": files["method.R"], "cases.tsv": data}, "evaluate.R", report["method"],
                           timeout=45)
        passed = compare(checks, output, report["statistics"]["output_fields"])
        challenge["status"] = "pass" if passed else "fail"
    except (ValueError, OSError, ArithmeticError) as exc:
        challenge.update(status="error", failed_stage=challenge["status"],
                         error=str(exc) if isinstance(exc, q.AuditError) else type(exc).__name__)
        raise
    finally:
        challenge["finished_at"] = q.now()
        save()
