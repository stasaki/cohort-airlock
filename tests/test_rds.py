"""Plain R data frames (.rds) read with pyreadr. Fixtures: tests/data/pheno (make_fixtures.R)."""

from pathlib import Path

import pytest

import formats
import server
from airlock_core.guard import IdGuard

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    return server


def test_rds_handler_depends_on_sidecar_presence():
    assert formats.detect(DATA / "pheno/pheno.rds").name == "rds"
    assert formats.detect(DATA / "omics/dummy_expr.rds").name == "omics_sidecar"


def test_describe_summarizes_without_ids_or_extremes(srv):
    out = srv.describe_file("pheno/pheno.rds")
    assert out.startswith("pheno.rds: 40 rows × 7 columns")
    assert "- projid: ID column (values hidden)" in out
    assert "- age_death: numeric" in out and "withheld" in out and "p95=" not in out and "max" not in out
    assert "GTX" not in out


def test_row_names_are_dropped(srv):
    out = srv.describe_file("pheno/pheno_rownames.rds")
    assert out.startswith("pheno_rownames.rds: 40 rows × 6 columns") and "GTX" not in out


def test_value_counts_suppresses_small_categories(srv):
    out = srv.value_counts("pheno/pheno.rds", "dx")
    assert "NCI\t20" in out and "AD\t17" in out and "FTD" not in out
    assert "(other: 1 categories)\t<5" in out


def test_value_counts_refuses_id_columns(srv):
    assert "ID columns" in srv.value_counts("pheno/pheno.rds", "projid")


def test_lists_are_refused_with_a_hint(srv):
    out = srv.describe_file("pheno/a_list.rds")
    assert out.startswith("Error: No omics sidecar") and "could not be read as a data frame" in out


def test_list_files_shows_the_format(srv):
    out = srv.list_files("pheno")
    assert "pheno.rds" in out and "[rds]" in out


def test_list_columns_fall_back_to_rdata_and_are_named(srv):
    import pyreadr
    with pytest.raises(Exception):
        pyreadr.read_r(str(DATA / "pheno/pheno_listcol.rds"))  # the case the fallback is for
    out = srv.describe_file("pheno/pheno_listcol.rds")
    assert out.startswith("pheno_listcol.rds: 40 rows × 7 columns")
    assert "List columns (not summarized): visits" in out and "GTX" not in out
    assert "NCI\t20" in srv.value_counts("pheno/pheno_listcol.rds", "dx")
