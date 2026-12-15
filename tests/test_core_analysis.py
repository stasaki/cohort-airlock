"""airlock_core for analysis airlocks (airlock-questions): number and message format, the analysis rules, the row
release check, the calling project, audit fields. See docs/airlock-questions-plan.md, section 3."""

import datetime
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from airlock_core import (AuditLog, IdGuard, ProjectTokens, check_rows, format_number, sanitize_text, settings,
                          withheld_rows)
from airlock_core import caller
from airlock_core.release import REASON_CELL, REASON_COLUMN, REASON_ID, REASON_N

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"
RADC = ROOT / "config" / "profiles" / "radc-rosmap" / "privacy_rules.toml"


# ---------------------------------------------------------------- format_number, sanitize_text
def test_format_number():
    assert format_number(400, "count") == "400" and format_number(12.0, "count") == "12"
    assert format_number(0.0123456789, "estimate") == "1.23457e-02"
    assert format_number(-1500, "estimate") == "-1.50000e+03"
    assert [format_number(v, "estimate") for v in (None, float("nan"), math.inf, -math.inf)] == \
        [None, None, "Inf", "-Inf"]
    assert format_number(datetime.date(2026, 11, 27), "date") == "2026-11-27"
    assert format_number("2026-11-27T10:00:00", "date") == "2026-11-27"
    with pytest.raises(ValueError):
        format_number(1, "percent")


def test_sanitize_text():
    assert sanitize_text("Model failed to converge with max|grad| = 0.00213 (tol = 0.002)") == \
        "Model failed to converge with max|grad| = #.##### (tol = #.###)"
    assert sanitize_text("level 'GTX-0001'\n\t not   found") == "level GTX-#### not found"
    assert sanitize_text("“quoted” ‘text’ `x` ٣") == "quoted text x #"  # Unicode quotes and digits too
    assert sanitize_text("x" * 500, 160) == "x" * 160
    assert sanitize_text(None) is None


SANITIZE_R = r"""
sanitize_text <- function(text, max_length = 160L) {
  text <- gsub("\\p{Nd}", "#", text, perl = TRUE)
  text <- gsub("[`'\"\\p{Pi}\\p{Pf}]", "", text, perl = TRUE)
  substr(trimws(gsub("[[:space:]]+", " ", text)), 1L, max_length)
}
x <- jsonlite::fromJSON(file("stdin"))
cat(jsonlite::toJSON(list(
  sanitized = sanitize_text(x$texts, 40L),
  estimates = sprintf("%.5e", x$numbers),
  counts = sprintf("%.0f", x$counts)), auto_unbox = FALSE))
"""


@pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")
def test_same_text_as_the_r_engine(tmp_path):
    """The engine (R) and the server (Python) must format and sanitise the same way."""
    script = tmp_path / "same_text.R"
    script.write_text(SANITIZE_R)
    texts = ["fit: 12 iterations, 'x' == 3.5e-04", "  tabs\tand\nnewlines  ", "«guillemets» “curly”", "ok"]
    numbers = [0.0123456789, -1500.0, 1e-300, 123456789.123, 0.5, 2.5e10]
    counts = [0, 7, 400, 123456]
    r = subprocess.run(["Rscript", "--vanilla", str(script)], capture_output=True, text=True,
                       input=json.dumps({"texts": texts, "numbers": numbers, "counts": counts}))
    if r.returncode != 0 and "jsonlite" in r.stderr:
        pytest.skip("R package jsonlite is not installed")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["sanitized"] == [sanitize_text(t, 40) for t in texts]
    assert out["estimates"] == [format_number(v, "estimate") for v in numbers]
    assert out["counts"] == [format_number(v, "count") for v in counts]


# ---------------------------------------------------------------- analysis_rules
@pytest.fixture
def clean_env(monkeypatch):
    for var, _ in [*settings.ANALYSIS_FLOORS.values(), *settings.ANALYSIS_CEILINGS.values()]:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.delenv("PRIVACY_RULES_FILE", raising=False)
    monkeypatch.setenv("PRIVACY_PROFILE", "none")
    return monkeypatch


def test_analysis_rules_defaults(clean_env):
    r = settings.analysis_rules()
    assert {k: r[k] for k in r if k != "rules_hash"} == \
        {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160}
    assert len(r["rules_hash"]) == 64 and settings.analysis_rules()["rules_hash"] == r["rules_hash"]


def test_analysis_rules_may_only_be_stricter(clean_env):
    clean_env.setenv("QUESTIONS_MIN_CELL", "20")
    clean_env.setenv("DIGIT_RUN", "5")
    r = settings.analysis_rules()
    assert r["min_cell"] == 20 and r["digit_run"] == 5
    for var, value in [("QUESTIONS_MIN_CELL", "9"), ("QUESTIONS_MIN_N", "10"), ("QUESTIONS_MIN_ORDINAL_LEVEL", "1"),
                       ("DIGIT_RUN", "7"), ("MESSAGE_LENGTH", "1000"), ("QUESTIONS_MIN_N", "fifty"),
                       ("QUESTIONS_MIN_N", "0")]:
        clean_env.setenv(var, value)
        with pytest.raises(settings.SettingError, match=var):
            settings.analysis_rules()
        clean_env.delenv(var)


def test_rules_hash_follows_values_and_rule_files(clean_env, tmp_path):
    base = settings.analysis_rules()["rules_hash"]
    clean_env.setenv("QUESTIONS_MIN_N", "60")
    assert settings.analysis_rules()["rules_hash"] != base
    clean_env.delenv("QUESTIONS_MIN_N")
    profile = tmp_path / "p.toml"
    profile.write_text(RADC.read_text())
    clean_env.setenv("PRIVACY_PROFILE", str(profile))
    with_profile = settings.analysis_rules()["rules_hash"]
    assert with_profile != base
    profile.write_text(RADC.read_text() + '\n[forbidden]\ncolumns = ["site_name"]\n')
    assert settings.analysis_rules()["rules_hash"] != with_profile


def test_analysis_rules_need_the_privacy_profile(clean_env):
    clean_env.delenv("PRIVACY_PROFILE")
    with pytest.raises(settings.MissingSetting):
        settings.analysis_rules()


# ---------------------------------------------------------------- check_rows, withheld_rows
RULES = {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160}
COLUMNS = ["x", "y", "stratum", "population", "status_detail", "n", "effect", "p", "data_hash"]
COUNTS = {"n": 400, "x_levels": [250, 150], "s_levels": [200, 200], "xs_cells": [120, 130, 80, 70],
          "events": [90, 310], "ordinal_levels": [100, 100, 100, 100]}


@pytest.fixture
def guard():
    g = IdGuard(DATA / "dummy_sample_ids.txt")
    g.ensure()
    return g


def row(**changes):
    base = {"x": "e4", "y": "plaque_density", "stratum": None, "population": "North and South, model complete cases",
            "status_detail": None, "n": "400", "effect": "1.51234e+00", "p": "3.21000e-12",
            "data_hash": "9f2c4b7e1a00112233445566778899aa"}
    return {**base, **changes}


def check(rows, counts=COUNTS, **kw):
    kw.setdefault("columns", COLUMNS)
    kw.setdefault("exempt", {"data_hash"})
    return check_rows(rows, counts, rules=RULES, **kw)


def test_clean_rows_pass(guard):
    v = check([row(), row(stratum="carrier")], guard=guard)
    assert v.passed and v.reason is None and not any(v.hits.values())


@pytest.mark.parametrize("cell, kind", [
    ("GTX-0001", "n_exact"),
    ("restricted to GTX-0002", "n_token"),
    ("sampleGTX0003x", "n_substring"),
])
def test_ids_in_cells_withhold(guard, cell, kind):
    v = check([row(stratum=cell)], guard=guard)
    assert not v.passed and v.reason == REASON_ID and v.hits[kind] >= 1
    assert "GTX" not in v.reason  # the reason is a category only


def test_id_column_names_withhold(guard):
    v = check([row(status_detail="Missing value in pid column")], guard=guard, key_names=["pid", "sample_id"])
    assert v.reason == REASON_ID and v.hits["n_name"] == 1


def test_numbers_inside_text_withhold(guard):
    v = check([row(population="North and South, 17 excluded")], guard=guard)
    assert v.reason == REASON_ID and v.hits["n_numeric_token"] == 1
    assert check([row(population="North and South, # excluded")], guard=guard).passed  # sanitised text passes


def test_digit_runs_outside_hash_columns_withhold(guard):
    assert check([row(n="1234567")], guard=guard).hits["n_digit_run"] == 1
    assert check([row(data_hash="12345678901234567890abcdef")], guard=guard).passed  # exempt column
    assert check([row(effect="1.23457e-02")], guard=guard).passed  # %.5e never has 6 digits in a row


@pytest.mark.parametrize("counts, reason", [
    ({**COUNTS, "n": 49}, REASON_N),
    ({**COUNTS, "x_levels": [395, 5]}, REASON_CELL),
    ({**COUNTS, "xs_cells": {"a": 120, "b": 9, "c": 200, "d": 71}}, REASON_CELL),
    ({**COUNTS, "events": [3, 397]}, REASON_CELL),
    ({**COUNTS, "s_levels": [395, 5]}, REASON_CELL),
    ({**COUNTS, "ordinal_levels": [200, 196, 4]}, REASON_CELL),
    ({**COUNTS, "ordinal_levels": [200, 195, 5]}, None),
    ({"n": None}, None),  # not applicable: no counts to check
])
def test_count_thresholds(guard, counts, reason):
    v = check([row()], counts=counts, guard=guard)
    assert v.reason == reason and v.passed == (reason is None)


def test_unexpected_columns_withhold(guard):
    assert check([{**row(), "residuals": "x"}], guard=guard).reason == REASON_COLUMN


def test_engine_hits_withhold(guard):
    v = check([row()], guard=guard, extra_hits={"n_exact": 0, "n_substring": 2})
    assert v.reason == REASON_ID and v.hits["n_substring"] == 2


def test_one_reason_when_several_apply(guard):
    v = check([{**row(stratum="GTX-0001"), "residuals": 1}], counts={**COUNTS, "n": 10}, guard=guard)
    assert v.reason == REASON_COLUMN  # the last of: ID-like content, n below minimum, cell below, column


def test_withheld_rows_keep_no_values():
    rows = withheld_rows([row(), row(stratum="carrier")], REASON_CELL, value_columns=["n", "effect", "p"])
    assert all(r["n"] is None and r["effect"] is None and r["p"] is None for r in rows)
    assert all(r["status"] == "withheld" and r["status_detail"] == REASON_CELL for r in rows)
    assert rows[1]["stratum"] == "carrier" and rows[0]["x"] == "e4"


# ---------------------------------------------------------------- caller
def test_project_tokens(tmp_path):
    f = tmp_path / "tokens"
    t1 = caller.add_project(f, "project-a")
    t2 = caller.add_project(f, "project-b")
    tokens = ProjectTokens(f)
    assert tokens.project(f"Bearer {t1}") == "project-a" and tokens.project(f"bearer  {t2} ") == "project-b"
    for bad in [None, "", t1, f"Basic {t1}", "Bearer ", f"Bearer {t1}x"]:
        assert tokens.project(bad) is None, bad
    assert t1 not in f.read_text() and t2 not in f.read_text()  # only hashes are kept
    assert oct(f.stat().st_mode & 0o777) == "0o600"


def test_new_token_replaces_the_old_one_and_remove(tmp_path):
    f = tmp_path / "tokens"
    old = caller.add_project(f, "p1")
    tokens = ProjectTokens(f)
    assert tokens.project(f"Bearer {old}") == "p1"
    new = caller.add_project(f, "p1")
    assert tokens.project(f"Bearer {old}") is None and tokens.project(f"Bearer {new}") == "p1"  # file re-read
    caller.remove_project(f, "p1")
    assert tokens.project(f"Bearer {new}") is None


def test_missing_token_file_and_bad_project_names(tmp_path):
    assert ProjectTokens(tmp_path / "none").project("Bearer abc") is None
    for bad in ["", "a b", "../x", "-x", "x/y"]:
        with pytest.raises(ValueError):
            caller.add_project(tmp_path / "tokens", bad)


def test_caller_cli(tmp_path):
    f = tmp_path / "tokens"
    r = subprocess.run([sys.executable, "-m", "airlock_core.caller", "add", str(f), "demo"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    token = r.stdout.strip()
    assert ProjectTokens(f).project(f"Bearer {token}") == "demo"


# ---------------------------------------------------------------- audit
def test_audit_extra_fields(tmp_path):
    AuditLog(tmp_path).write("run_question", {"x": "e4"}, "rows", "ok",
                             extra={"caller": "demo", "spec_id": "ab" * 32, "status": "overwritten?"})
    rec = json.loads((tmp_path / "calls.jsonl").read_text())
    assert rec["caller"] == "demo" and rec["spec_id"] == "ab" * 32
    assert rec["status"] == "ok"  # extra fields never replace the standard ones
