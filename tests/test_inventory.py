import csv
import gzip
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import inventory
from airlock_core.guard import IdGuard

DATA = Path(__file__).resolve().parent / "data"
IDS = DATA / "dummy_sample_ids.txt"


@pytest.fixture(autouse=True)
def ids(monkeypatch):
    monkeypatch.setenv("SAMPLE_ID_FILE", str(IDS))


@pytest.fixture
def tree(tmp_path):
    """An old-style project folder with real data mixed in (dummy IDs only)."""
    p = tmp_path / "Projects" / "project1"
    for d in ["script", "data", "output", "data/fastq"]:
        (p / d).mkdir(parents=True)
    (p / "script/qc.R").write_text('exclude <- c("GTX-0003", "GTX-0007")\nx <- 17\n')
    (p / "script/plot.py").write_text("import pandas as pd\n")
    (p / "data/GTX-0001_expr.tsv").write_text("gene\tvalue\nA\t1.5\n")
    (p / "data/17_rna.tsv").write_text("gene\tvalue\nA\t2\n")
    (p / "output/counts.tsv").write_text("group\tn\nAD\t17\n")
    with gzip.open(p / "output/matrix.tsv.gz", "wt") as f:
        f.write("gene\t" + "\t".join(f"GTX-{i:04d}" for i in range(1, 11)) + "\n")
    (p / "output/model.rds").write_bytes(b"\x1f\x8b" + gzip.compress(b"X\n\x00\x00\x00\x03")[2:])
    for i in range(1, 31):
        (p / f"data/fastq/GTX-{i:04d}_R1.fastq.gz").write_bytes(gzip.compress(b"@r1\nACGT\n+\nIIII\n"))
    (p / "link_to_data").symlink_to(tmp_path / "Data")
    return tmp_path


def run(tmp_path, *roots, max_files=20):
    out = tmp_path / "out"
    assert inventory.main([str(out), *roots, "--max-files", str(max_files)]) == 0
    with open(out / "inventory.tsv") as f:
        masked = list(csv.DictReader(f, delimiter="\t"))
    with open(out / "inventory_full.tsv") as f:
        full = list(csv.DictReader(f, delimiter="\t"))
    return out, masked, full


def by_path(rows):
    return {r["path"]: r for r in rows}


def test_masked_list_has_no_ids(tree):
    out, masked, _ = run(tree, f"{tree / 'Projects'}=/home/me/Projects")
    text = (out / "inventory.tsv").read_text()
    assert "GTX" not in text and "17_rna" not in text
    rows = by_path(masked)
    assert rows["project1/data/<ID>.tsv"]["id_in_name"] == "yes"     # GTX-0001_expr.tsv and 17_rna.tsv
    assert {r["root"] for r in masked} == {"/home/me/Projects"}


def test_content_counts(tree):
    _, masked, _ = run(tree, f"{tree / 'Projects'}=/P")
    rows = by_path(masked)
    qc = rows["project1/script/qc.R"]
    assert (qc["ids_long"], qc["ids_short"], qc["format"]) == ("2", "1", "r")     # hard-coded exclusions; x <- 17
    assert rows["project1/script/plot.py"]["ids_long"] == "0"
    assert rows["project1/output/counts.tsv"]["ids_short"] == "1"                   # weak: an ordinary count
    m = rows["project1/output/matrix.tsv.gz"]
    assert (m["ids_long"], m["read"], m["format"]) == ("10", "gzip text", "tsv.gz")
    assert rows["project1/output/model.rds"]["read"] == "binary"


def test_big_folder_is_one_row(tree):
    _, masked, _ = run(tree, f"{tree / 'Projects'}=/P")
    d = by_path(masked)["project1/data/fastq"]
    assert (d["kind"], d["n_files"], d["format"], d["id_in_name"]) == ("dir", "30", "fastq.gz 30", "30 of 30")
    assert d["read"].startswith("10 of 30 files read")
    assert not any(r["path"].startswith("project1/data/fastq/") for r in masked)


def test_symlink_not_followed(tree):
    _, masked, _ = run(tree, f"{tree / 'Projects'}=/P")
    link = by_path(masked)["project1/link_to_data"]
    assert link["kind"] == "symlink" and "points outside the scanned folder" in link["note"]


def test_full_list_maps_keys_to_real_paths(tree):
    out, masked, full = run(tree, f"{tree / 'Projects'}=/P")
    assert [r["key"] for r in masked] == [r["key"] for r in full]
    real = {r["key"]: r["path"] for r in full}
    key = next(r["key"] for r in masked if r["path"] == "project1/data/<ID>.tsv")
    assert real[key] in {"project1/data/GTX-0001_expr.tsv", "project1/data/17_rna.tsv"}
    assert os.stat(out / "inventory_full.tsv").st_mode & 0o777 == 0o600


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_history_is_checked(tree):
    repo = tree / "Projects" / "project1"
    git = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t",
                                     "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)
    git("init", "-q")
    git("add", "data/GTX-0001_expr.tsv", "output/matrix.tsv.gz", "script/plot.py")
    git("commit", "-qm", "data")
    git("rm", "-q", "data/GTX-0001_expr.tsv")
    git("commit", "-qm", "remove")
    (repo / "data/GTX-0001_expr.tsv").unlink(missing_ok=True)
    _, masked, _ = run(tree, f"{tree / 'Projects'}=/P")
    note = next(r["note"] for r in masked if r["kind"] == "git")
    assert "commits 2" in note and "files in history 3 (1 no longer in the folder)" in note
    assert "files with long IDs 1" in note                                       # the gzipped matrix
    assert "paths with IDs in names 1" in note and "data/ 1" in note and "output/ 1" in note
    assert "GTX" not in note


def test_fast_matcher_agrees_with_guard():
    guard = IdGuard(IDS)
    guard.ensure()
    ids = inventory.Ids(guard)
    for tok in ["GTX-0003", "gtx0003_dlpfc", "17", "x17", "GTX-00", "chr17", "0.17", "GTX0012RNA"]:
        long, short = ids.find(tok)
        assert bool(long or short) == guard.text_has_id(tok, strict=True), tok


def test_missing_id_list_writes_nothing(tree, monkeypatch, tmp_path):
    monkeypatch.setenv("SAMPLE_ID_FILE", str(tmp_path / "none.txt"))
    assert inventory.main([str(tmp_path / "out"), str(tree / "Projects")]) == 1
    assert not (tmp_path / "out").exists()


# ---------------------------------------------------------------- speed: binary files, package folders, progress
def test_binary_is_decided_from_the_first_8_kb(tree):
    p = tree / "Projects/project1/output"
    (p / "late_nul.txt").write_bytes(b"x" * 9000 + b"\x00GTX-0003\n")      # text start: scanned
    (p / "table.parquet").write_bytes(b"PAR1\x00\x00" + b"GTX-0003 " * 10)  # NUL at the start: binary
    rows = by_path(run(tree, f"{tree / 'Projects'}=/P")[1])
    assert rows["project1/output/late_nul.txt"]["ids_long"] == "1"
    assert rows["project1/output/table.parquet"]["read"] == "binary"


@pytest.fixture
def with_packages(tree):
    p = tree / "Projects/project1"
    for i in range(5):
        d = p / f"webapp/node_modules/pkg{i}/lib"
        d.mkdir(parents=True)
        (d / "index.js").write_text("module.exports = 1\n")
    (p / "webapp/node_modules/pkg0/GTX-0005.json").write_text('{"id": "GTX-0005"}\n')
    (p / "envs/py/conda-meta").mkdir(parents=True)
    (p / "envs/py/conda-meta/history").write_text("# cmd: conda create\n")
    (p / "envs/py/bin").mkdir()
    (p / "envs/py/bin/python").write_text("#!/bin/sh\n")
    (p / "webapp/app.js").write_text("fetch('/api')\n")
    return tree


def test_package_folders_get_one_row(with_packages):
    tree = with_packages
    _, masked, _ = run(tree, f"{tree / 'Projects'}=/P")
    rows = by_path(masked)
    nm = rows["project1/webapp/node_modules"]
    assert (nm["kind"], nm["n_files"], nm["id_in_name"]) == ("dir", "6", "1 of 6")
    assert "package or cache folder" in nm["note"] and nm["ids_long"] == "1"
    env = rows["project1/envs/py"]
    assert env["kind"] == "dir" and "conda environment" in env["note"] and env["n_files"] == "2"
    assert "project1/webapp/app.js" in rows
    assert not any("/node_modules/" in r["path"] or r["path"].startswith("project1/envs/py/") for r in masked)


def test_no_skip_walks_everything(with_packages, tmp_path):
    tree = with_packages
    out = tmp_path / "out2"
    assert inventory.main([str(out), f"{tree / 'Projects'}=/P", "--no-skip"]) == 0
    text = (out / "inventory.tsv").read_text()
    assert "node_modules/pkg1/lib/index.js" in text and "envs/py/bin/python" in text


def test_extra_skip_names(with_packages, tmp_path):
    tree = with_packages
    out = tmp_path / "out3"
    assert inventory.main([str(out), f"{tree / 'Projects'}=/P", "--skip", "webapp"]) == 0
    with open(out / "inventory.tsv") as f:
        rows = by_path(csv.DictReader(f, delimiter="\t"))
    assert rows["project1/webapp"]["kind"] == "dir" and "project1/webapp/app.js" not in rows


def test_progress_masks_ids(tree, monkeypatch, capsys):
    monkeypatch.setattr(inventory, "PROGRESS_SECONDS", 0)
    (tree / "Projects/project1/data/GTX-0009").mkdir()
    (tree / "Projects/project1/data/GTX-0009/x.txt").write_text("a\n")
    run(tree, f"{tree / 'Projects'}=/P")
    err = capsys.readouterr().err
    assert "files read" in err and "<ID>" in err and "GTX" not in err
