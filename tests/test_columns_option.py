"""describe_file options {"columns": ...} for wide tables (text tables and .rds)."""

from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

import server
from airlock_core import caller
from airlock_core.guard import IdGuard

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture
def wide(monkeypatch, tmp_path):
    """A dummy table with 250 columns: an ID column, then x000..x239, then tangles_a..tangles_i."""
    ids = [f"GTX-{i:04d}" for i in range(1, 41)]
    cols = {"projid": ids} | {f"x{i:03d}": range(40) for i in range(240)} | {f"tangles_{c}": range(40) for c in "abcdefghi"}
    pd.DataFrame(cols).to_csv(tmp_path / "wide.csv", index=False)
    monkeypatch.setattr(server, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    return server


def test_wide_tables_say_how_to_see_the_rest(wide):
    out = wide.describe_file("wide.csv")
    assert "… and 50 more columns" in out and 'columns="name1,name2"' in out
    assert "tangles_i" not in out


def test_columns_option_selects_by_part_of_name(wide):
    out = wide.describe_file("wide.csv", {"columns": "TANGLES, projid"})
    assert out.splitlines()[0] == "wide.csv [10 of 250 columns]: 40 rows × 10 columns"
    assert "- tangles_i: numeric" in out and "- projid: ID column (values hidden)" in out
    assert "x001" not in out and "GTX" not in out and "more columns" not in out


def test_columns_option_with_no_match(wide):
    assert "No columns match" in wide.describe_file("wide.csv", {"columns": "nothing_like_this"})


def test_columns_option_on_rds(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    out = server.describe_file("pheno/pheno.rds", {"columns": "braak,age"})
    assert out.splitlines()[0].startswith("pheno.rds [2 of 7 columns]")
    assert "- braaksc: numeric" in out and "- age_death: numeric" in out and "- dx:" not in out


def test_columns_argument_is_the_same_as_the_option(wide):
    # agents write describe_file(path, columns=...) as in shape_counts; it used to be dropped without a word
    assert wide.describe_file("wide.csv", columns="TANGLES, projid") == \
        wide.describe_file("wide.csv", {"columns": "TANGLES, projid"})
    assert wide.describe_file("wide.csv", {"columns": "tangles"}, columns="tangles").startswith("wide.csv [9 of 250")


def test_columns_given_twice_differently_is_refused(wide):
    assert "given twice" in wide.describe_file("wide.csv", {"columns": "x001"}, columns="tangles")


def test_columns_on_a_format_without_columns_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    vcf = next(p for p in DATA.rglob("*.vcf*") if p.is_file())
    out = server.describe_file(str(vcf.relative_to(DATA)), columns="x")
    assert "has no columns option" in out


@pytest.mark.anyio
async def test_unknown_arguments_are_still_dropped_by_the_mcp_library(wide, monkeypatch, tmp_path):
    """A record of the library behaviour that made this argument necessary: if this starts failing, mcp rejects
    unknown arguments itself and agents get an error for a misspelt one too."""
    tokens = tmp_path / "tokens"
    monkeypatch.setattr(wide, "STATS_TOKENS", caller.ProjectTokens(tokens))
    context = SimpleNamespace(headers={"authorization": "Bearer " + caller.add_project(tokens, "test")})
    r = await wide.mcp.call_tool("describe_file", {"path": "wide.csv", "colums": "tangles"}, context=context)
    assert "250 columns" in str(r)
