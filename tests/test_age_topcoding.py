"""Ages above 89 in what airlock-stats itself shows (describe_file, value_counts), for the [age] columns of the
privacy rules (base + profile): statistics above 89 are shown as "90+", values above 89 are never shown as a
category. HIPAA Safe Harbor groups ages 90 and over; with few people a high quantile or a mean is close to one
person's age. Nothing is shown that was hidden before (no merged "90+" count)."""

import re
from pathlib import Path

import pytest

import server
from airlock_core import cells
from airlock_core.guard import IdGuard, PrivacyRules

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "tests" / "data"
BASE = ROOT / "airlock_core" / "privacy_rules.toml"
RADC = ROOT / "config" / "profiles" / "radc-rosmap" / "privacy_rules.toml"


def numbers_above_89(line: str) -> list[float]:
    return [float(x) for x in re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.+])", line) if float(x) > 89]


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.setattr(server, "RULES", PrivacyRules([BASE]))
    return tmp_path


# ---------------------------------------------------------------- airlock_core
def test_core_labels():
    assert cells.age_top(89) == "90+"
    assert [cells.sig_age(x, 89) for x in (85.44, 89, 89.01, 92.05, float("nan"), None)] == \
        ["85.44", "89", "90+", "90+", "NA", "NA"]
    assert [cells.above_age(v, 89) for v in ("92", "89", "90+", "unknown", " 101.5 ", "", None)] == \
        [True, False, False, False, True, False, False]


def test_age_columns_come_from_the_rules():
    age_max, cols = PrivacyRules([BASE]).age_columns()
    assert age_max == 89 and "agedeath" in cols and "agebl" not in cols
    _, cols = PrivacyRules([BASE, RADC]).age_columns()
    assert "agebl" in cols  # the profile's age names count too


# ---------------------------------------------------------------- describe_file
def test_small_rds_withholds_age_statistics(monkeypatch, srv):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    out = server.describe_file("pheno/pheno.rds")
    age = next(line for line in out.splitlines() if line.startswith("- age_death:"))
    assert "withheld" in age and "p50=" not in age
    assert not numbers_above_89(age.replace("unique=", "unique ")), age
    assert "- braaksc: numeric" in out  # other columns unchanged


def test_mean_above_89_is_top_coded(srv):
    (srv / "t.tsv").write_text("age_death\tscore\n" + "".join(f"{a}\t{a}\n" for a in (91, 93, 95, 97, 99, 101) * 10))
    out = server.describe_file("t.tsv")
    age = next(line for line in out.splitlines() if line.startswith("- age_death:"))
    score = next(line for line in out.splitlines() if line.startswith("- score:"))
    assert "mean=90+" in age and "p5=90+" in age and "p95=90+" in age
    assert "sd=" in age and "sd=90+" not in age  # the spread is not an age
    assert "mean=96" in score  # not an age column: unchanged


def test_string_age_values_above_89_are_not_shown(srv):
    ages = ["95"] * 6 + ["90+"] * 5 + ["80"] * 5 + ["unknown"]
    (srv / "t.csv").write_text("age_at_visit,x\n" + "".join(f"{a},{i % 2}\n" for i, a in enumerate(ages)))
    out = server.describe_file("t.csv")
    line = next(line for line in out.splitlines() if line.startswith("- age_at_visit:"))
    assert "80=5" in line and "90+=5" in line and "95" not in line, line  # "90+" as written is already grouped


def test_profile_age_columns_are_top_coded(monkeypatch, srv):
    (srv / "t.tsv").write_text("age_bl\n" + "".join(f"{a}\n" for a in (70, 80, 92, 94, 96, 98) * 10))
    assert "p95=98" in server.describe_file("t.tsv")  # base rules only: age_bl is not an age column
    monkeypatch.setattr(server, "RULES", PrivacyRules([BASE, RADC]))
    assert "p95=90+" in server.describe_file("t.tsv")


def test_omics_sidecar_sample_annotations(srv):
    import json
    import os
    import shutil
    shutil.copytree(DATA / "omics", srv / "omics")
    meta = srv / "omics" / "dummy_expr.stats" / "metadata.json"
    t = json.loads(meta.read_text())["source"]["mtime"]
    os.utime(srv / "omics" / "dummy_expr.rds", (t, t))
    out = server.describe_file("omics/dummy_expr.rds", {"part": "samples"})
    age = next(line for line in out.splitlines() if line.startswith("- age_death:"))
    assert "withheld" in age and not numbers_above_89(age.replace("unique=", "unique ")), age


# ---------------------------------------------------------------- value_counts
def test_value_counts_never_shows_ages_above_89(srv):
    (srv / "t.tsv").write_text("age_death\n" + "95\n" * 6 + "92\n" * 3 + "70\n" * 5)
    out = server.value_counts("t.tsv", "age_death")
    assert out.splitlines()[1:] == ["70\t5", "(other: 2 categories)\t9"], out  # no merged "90+" row


def test_value_counts_of_a_single_row_age_file(srv):
    (srv / "t.csv").write_text("age_at_death\n95\n")
    assert server.value_counts("t.csv", "age_at_death").splitlines()[1:] == ["(other: 1 categories)\t<5"]


def test_value_counts_of_other_columns_unchanged(srv):
    (srv / "t.tsv").write_text("score\n" + "95\n" * 6 + "50\n" * 5)
    out = server.value_counts("t.tsv", "score")
    assert "95\t6" in out and "90+" not in out


def test_value_counts_keeps_missing_values(srv):
    (srv / "t.tsv").write_text("age_death\n" + "95\n" * 5 + "NA\n" * 5 + "70\n" * 5)
    out = server.value_counts("t.tsv", "age_death")
    assert "<NA>\t5" in out and "70.0\t5" in out and "95" not in out and "(other: 1 categories)\t5" in out
