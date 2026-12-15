"""shape_counts: counts of value shapes per column or per line, never values or IDs."""

from pathlib import Path

import pandas as pd
import pytest

import server
from airlock_core.guard import IdGuard
from shapes import shape

DATA = Path(__file__).resolve().parent / "data"


@pytest.mark.parametrize("value, expected", [
    ("12.5", "9.9"), ("0.00001", "9.9"), ("3e-05", "9e-9"), ("1E5", "9e9"), ("-0.5", "-9.9"), ("007", "9"),
    ("chr1", "A9"), ("<0.01", "<9.9"), ("M", "A"), ("Female", "A"), ("Lewy  body", "A A"),
    ("GTX-0001", "A-9"), ("A+", "A+"), ("NA", "NA"), (" NaN ", "NaN"), ("TRUE", "TRUE"), ("", "(empty)"),
    ("a\tb", "A\\tA"), (" 12", " 9"), ("日本語", "A"),
])
def test_shape(value, expected):
    assert shape(value) == expected


def test_long_shapes_are_cut():
    s = shape(" ".join(["word"] * 100))
    assert s.endswith("…") and len(s) == 61


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    return server


def _table(tmp_path):
    n = 40
    df = pd.DataFrame({
        "projid": [f"GTX-{i:04d}" for i in range(1, n + 1)],
        "age": ["NA"] * 6 + [str(70 + i) for i in range(n - 7)] + ["90+"],
        "pval": ["<0.01"] * 10 + ["0.00001"] * 25 + ["1e-3"] * 5,
        "dx": ["AD"] * 20 + ["control"] * 19 + [""],
    })
    df.to_csv(tmp_path / "pheno.csv", index=False)


def test_columns_mode_counts_shapes_as_written(srv, tmp_path):
    _table(tmp_path)
    out = srv.shape_counts("pheno.csv")
    assert out.startswith("pheno.csv: 40 rows × 4 columns")
    assert "- projid (ID column): 1 shape\n    A-9\t40" in out
    assert "- age: 3 shapes\n    9\t33\n    NA\t6\n    (other: 1 shape)\t<5" in out   # 90+ appears once
    assert "    9.9\t25\n    <9.9\t10\n    9e-9\t5" in out                             # 0.00001 not parsed to 1e-05
    assert "- dx: 2 shapes\n    A\t39\n    (other: 1 shape)\t<5" in out               # the one empty dx is rare
    assert "GTX" not in out and "control" not in out and "90" not in out


def test_columns_option_and_top(srv, tmp_path):
    _table(tmp_path)
    out = srv.shape_counts("pheno.csv", columns="pv,DX", top=1)
    assert out.splitlines()[0] == "pheno.csv [2 of 4 columns]: 40 rows × 4 columns"
    assert "- pval: 3 shapes\n    9.9\t25\n    (other: 2 shapes)\t15" in out
    assert "age" not in out
    assert "No columns match" in srv.shape_counts("pheno.csv", columns="nothing_like_this")


def test_sample_columns_are_pooled(srv, tmp_path):
    ids = [f"GTX-{i:04d}" for i in range(1, 11)]
    df = pd.DataFrame({"gene": [f"g{i}" for i in range(30)]} | {s: [f"{j}.5" for j in range(30)] for s in ids})
    df.to_csv(tmp_path / "expr.tsv", sep="\t", index=False)
    out = srv.shape_counts("expr.tsv")
    assert "- [10 sample columns (names are sample IDs)]: 1 shape\n    9.9\t300" in out
    assert "- gene: 1 shape\n    A9\t30" in out
    assert "GTX" not in out


def test_typed_tables_work(srv, monkeypatch):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    out = srv.shape_counts("pheno/pheno.rds")
    assert out.startswith("pheno.rds: ") and "GTX" not in out and "Error" not in out


def test_lines_mode_shows_delimiters_quotes_and_line_endings(srv, tmp_path):
    rows = ["# exported by a tool", "id,value,note"] + [f"GTX-{i:04d},{i}.5,ok" for i in range(1, 21)]
    rows += [f'GTX-{i:04d},{i}.5,"a, b"' for i in range(21, 27)]
    (tmp_path / "raw.csv").write_bytes(("\r\n".join(rows) + "\r\n").encode())
    out = srv.shape_counts("raw.csv", mode="lines")
    assert out.startswith("raw.csv: 28 lines, fields split at commas")
    assert "  A-9 | 9.9 | A  \\r\t20" in out
    assert '  A-9 | 9.9 | "A |  A"  \\r\t6' in out         # a quoted comma splits the field (" b" keeps its space)
    assert "(other: 2 shapes)\t<5" in out                    # comment and header lines are single lines
    assert "GTX" not in out and "exported" not in out


def test_lines_mode_compresses_repeated_fields(srv, tmp_path):
    line = "\t".join(["chr1", "100"] + ["0|1"] * 50)
    (tmp_path / "geno.txt").write_text("\n".join([line] * 8) + "\n")
    out = srv.shape_counts("geno.txt", mode="lines", options={"max_lines": "5"})
    assert out.startswith("geno.txt: first 5 lines, fields split at tabs")
    assert "  A9 | 9 | 9|9 ×50\t5" in out


def test_lines_mode_refuses_binary(srv, monkeypatch):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    assert "binary file" in srv.shape_counts("pheno/pheno.rds", mode="lines")


def test_bad_mode(srv, tmp_path):
    _table(tmp_path)
    assert 'mode must be "columns" or "lines"' in srv.shape_counts("pheno.csv", mode="rows")
