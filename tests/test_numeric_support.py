"""Minimum numeric support in airlock-stats. All files here are synthetic."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import server
from airlock_core import settings
from airlock_core.guard import IdGuard
from common import WITHHELD, numeric_summary
from formats._genostats import genotype_lines

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.setattr(server.CTX, "min_n", 50)
    return tmp_path


def assert_withheld(out):
    assert not out.startswith("Error"), out
    assert WITHHELD in out
    assert all(f"{key}=" not in out for key in ("mean", "sd", "p5", "p25", "p50", "p75", "p95"))


@pytest.mark.parametrize("n", [1, 2, 5, 49, 50, 51])
@pytest.mark.parametrize("ext", ["csv", "tsv", "parquet"])
def test_floor_applies_to_each_column_after_missing_values(root, n, ext):
    df = pd.DataFrame({"score": [73.25] * n + [None] * (100 - n), "complete": range(100)})
    fn = root / f"scores.{ext}"
    if ext == "parquet":
        df.to_parquet(fn, index=False)
    else:
        df.to_csv(fn, sep="\t" if ext == "tsv" else ",", index=False)
    out = server.describe_file(fn.name)
    assert "mean=49.5" in out
    line = next(line for line in out.splitlines() if line.startswith("- score:"))
    if n < 50:
        assert_withheld(line)
        assert "73.25" not in out
    else:
        assert "mean=73.25" in line and "p95=73.25" in line


def test_single_record_and_numeric_override(root):
    (root / "one.csv").write_text("score\n73.25\n")
    for options in ({}, {"format": "table", "STATS_MIN_N": "1", "min_n": "1"}):
        out = server.describe_file("one.csv", options)
        assert_withheld(out)
        assert "73.25" not in out


def test_nonfinite_and_nonnumeric_values_do_not_count(root):
    v = pd.Series([73.25] * 49 + [np.inf, -np.inf, None, np.nan, "bad"])
    assert_withheld(numeric_summary(v, server.CTX))
    assert numeric_summary(pd.Series([None, np.inf]), server.CTX) == "no numeric values"
    assert_withheld(numeric_summary(pd.Series([1] * 49 + [pd.NA], dtype="Int64"), server.CTX))


@pytest.mark.parametrize("column", ["individual_id", "Participant-ID", "person_id", "subject_id", "site_key"])
def test_contributors_count_on_valid_rows_even_when_not_displayed(root, monkeypatch, column):
    monkeypatch.setattr(server.CTX, "id_columns", frozenset({"site_key"}))
    df = pd.DataFrame({column: ["repeat"] * 50 + [f"person{i}" for i in range(50)],
                       "score": [73.25] * 50 + [None] * 50})
    df.to_csv(root / "long.csv", index=False)
    assert_withheld(server.describe_file("long.csv", columns="score"))
    assert_withheld(server.describe_file("long.csv", {"columns": "score"}))
    df["score"] = range(100)
    df.to_csv(root / "long.csv", index=False)
    assert "mean=49.5" in server.describe_file("long.csv", columns="score")
    df.loc[0, column] = None
    df.to_csv(root / "long.csv", index=False)
    assert_withheld(server.describe_file("long.csv", columns="score"))


def test_thresholds_cannot_be_lowered(root, monkeypatch):
    v = pd.Series(range(50))
    monkeypatch.setenv("STATS_MIN_N", "51")
    monkeypatch.setattr(server.CTX, "min_n", settings.stats_min_n())
    assert_withheld(numeric_summary(v, server.CTX))
    monkeypatch.setattr(server.CTX, "min_n", 1)
    assert_withheld(numeric_summary(v.iloc[:-1], server.CTX))
    monkeypatch.setattr(server.CTX, "min_cell", 51)
    assert_withheld(numeric_summary(v, server.CTX))


def test_pool_requires_distinct_sample_columns_with_finite_measurements(root, monkeypatch):
    ids = [f"SYN{i:04}" for i in range(50)]
    path = root / "ids.txt"
    path.write_text("\n".join(ids))
    monkeypatch.setattr(server.CTX, "guard", IdGuard(path))
    block = pd.DataFrame({k: [None] * 80 for k in ids})
    block[ids[0]] = 73.25
    block.to_csv(root / "matrix.csv", index=False)
    assert_withheld(server.describe_file("matrix.csv"))
    block.fillna(2.5).to_csv(root / "matrix.csv", index=False)
    assert "pooled distribution: mean=" in server.describe_file("matrix.csv")
    assert_withheld(server.describe_file("matrix.csv", columns=ids[0]))


def test_plink_phenotype_counts_people_not_rows(root):
    (root / "scores.fam").write_text("0 person1 0 0 1 73.25\n" * 60)
    assert_withheld(server.describe_file("scores.fam"))


def test_genotype_support_checks_both_axes_and_missing_calls(root):
    ids = [f"subject{i}" for i in range(50)]
    data = np.ones((50, 50))
    def show(d, names):
        return "\n".join(genotype_lines(d, "all", server.CTX, names))
    assert "mean=1" in show(data, ids)
    assert_withheld(show(data[:, :1], ids[:1]))
    assert_withheld(show(data[:1], ids))
    assert_withheld(show(data, ["same"] * 50))
    data[0, 0] = np.nan
    assert_withheld(show(data, ids))


@pytest.mark.parametrize("name,option", [("reads.bam", "max_reads"), ("reads_R1.fastq.gz", "max_reads"),
                                         ("calls_noindex.vcf", "max_records")])
def test_sampling_cannot_return_a_one_record_distribution(root, monkeypatch, name, option):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    assert_withheld(server.describe_file(f"genetics/{name}", {option: "1"}))


def test_direct_qc_table_does_not_bypass_the_sidecar_gate(root):
    sidecar = root / "study.stats"
    sidecar.mkdir()
    pd.DataFrame({"score": range(100)}).to_csv(sidecar / "feature_qc.tsv.gz", sep="\t", index=False)
    assert_withheld(server.describe_file("study.stats/feature_qc.tsv.gz", columns="score"))
