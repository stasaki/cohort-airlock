"""read_doc: allowlisted docs (meta/docs.txt) such as phenotype catalogs and dataset READMEs."""

from pathlib import Path

import pytest

import server
from airlock_core.guard import IdGuard, PrivacyRules

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"
DOCS = DATA / "docs"
STD = "Phenotype/catalogs/release"


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DOCS.resolve())
    monkeypatch.setattr(server, "DOCS_FILE", None)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.setattr(server, "RULES", PrivacyRules(ROOT / "airlock_core" / "privacy_rules.toml"))
    return server


# ---------------------------------------------------------------- listing and discovery
def test_no_args_lists_groups_with_labels(srv):
    out = srv.read_doc()
    assert "[Phenotype variables: one catalog per .rds]" in out and "(3 files)" in out
    assert f"{STD}/pheno_20260101_catalog.csv" in out
    assert "[Dataset READMEs]" in out and "RNAseq/ds1/README.md" in out
    assert "notes.txt" not in out and "outside" not in out


def test_list_files_marks_docs_and_the_files_they_describe(srv):
    out = srv.list_files(STD)
    assert "pheno_20260101_catalog.csv" in out and "doc: read_doc" in out
    rds = next(line for line in out.splitlines() if line.split()[1] == "pheno_20260101.rds")
    assert "described in pheno_20260101_catalog.csv" in rds
    assert "doc" not in srv.list_files("Phenotype").split("notes.txt")[1].splitlines()[0]


def test_describe_file_points_to_the_catalog(srv):
    out = srv.describe_file(f"{STD}/pheno_20260101.rds")
    assert f'read_doc("{STD}/pheno_20260101_catalog.csv")' in out


def test_no_allowlist_means_no_docs(srv, monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DOCS_FILE", str(tmp_path / "missing.txt"))
    assert "No docs are allowlisted" in srv.read_doc()
    assert "doc" not in srv.list_files(STD)


# ---------------------------------------------------------------- reading one file
def test_reads_an_allowlisted_file(srv):
    out = srv.read_doc(f"{STD}/pheno_20260101_catalog.csv")
    assert out.startswith("lines 0-4 of 5")
    assert "Tau tangle density" in out


def test_search_in_one_file_keeps_the_header(srv):
    out = srv.read_doc(f"{STD}/pheno_20260101_catalog.csv", search="TAU")
    lines = out.splitlines()
    assert lines[0] == '"TAU": 1 of 4 lines match'
    assert lines[1].startswith("variable,description") and "tangles" in lines[2] and len(lines) == 3


def test_offset_pages_and_repeats_the_header(srv, monkeypatch):
    monkeypatch.setattr(server, "MAX_RETURN_CHARS", 500 + 80)
    first = srv.read_doc(f"{STD}/pheno_20260101_catalog.csv")
    assert "(more: read_doc(path, offset=" in first
    nxt = int(first.split("offset=")[1].split(")")[0])
    second = srv.read_doc(f"{STD}/pheno_20260101_catalog.csv", offset=nxt)
    assert second.splitlines()[1].startswith("variable,")


def test_files_not_on_the_allowlist_are_refused(srv):
    assert "not an allowlisted doc" in srv.read_doc("Phenotype/notes.txt")
    assert "not an allowlisted doc" in srv.read_doc(f"{STD}/pheno_20260101.rds")


def test_paths_outside_data_are_refused(srv):
    assert srv.read_doc("../dummy_sample_ids.txt").startswith("Error: Cannot access paths outside")


def test_a_doc_with_an_id_is_refused_without_showing_it(srv):
    out = srv.read_doc("Phenotype/catalogs/extra/2026-01-20_leaky_catalog.csv")
    assert "look like sample IDs" in out and "GTX" not in out


# ---------------------------------------------------------------- searching a folder
def test_folder_search_finds_lines_in_every_doc(srv):
    out = srv.read_doc("", search="tau")
    assert out.startswith('"tau": 4 matching lines')
    assert f"== {STD}/pheno_20260101_catalog.csv (1 lines)" in out
    assert "tau_a" in out and "tau_b" in out and "RNAseq/ds1/README.md" in out
    assert "leaky_catalog.csv: skipped" in out and "GTX" not in out
    assert "notes.txt" not in out


def test_folder_search_stays_under_the_folder(srv):
    out = srv.read_doc("Phenotype/catalogs/extra", search="tau")
    assert "tau_a" in out and "pheno_20260101" not in out and "README" not in out


def test_pattern_parts_do_not_cross_folders():
    assert server._matches("a/b/x_catalog.csv", "a/*/*_catalog.csv")
    assert not server._matches("a/b/c/x_catalog.csv", "a/*/*_catalog.csv")
    assert not server._matches("a/b/x_catalog.csv.bak", "a/*/*_catalog.csv")


def test_gzipped_docs_are_read(srv, monkeypatch, tmp_path):
    import gzip
    import shutil
    root = tmp_path / "Data"
    shutil.copytree(DOCS, root)
    (root / "meta/docs.txt").write_text("Phenotype/*.csv.gz  gz catalogs\n")
    with gzip.open(root / "Phenotype/x_catalog.csv.gz", "wt") as f:
        f.write("variable,description\ntangles,Tau tangle density\n")
    monkeypatch.setattr(server, "DATA_ROOT", root.resolve())
    assert "Tau tangle density" in srv.read_doc("Phenotype/x_catalog.csv.gz")
    assert "tangles" in srv.read_doc("Phenotype", search="tau")
