"""export.py: lab.sh export copies to Projects/ only the summary files read_summary would return."""

import shutil
from pathlib import Path

import pytest

import export
import server
from airlock_core.guard import IdGuard, PrivacyRules

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"
SUMMARY = DATA / "projects" / "p1" / "summary"


@pytest.fixture(autouse=True)
def checks(monkeypatch):
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.setattr(server, "RULES", PrivacyRules(ROOT / "airlock_core" / "privacy_rules.toml"))


def run(src, out, *subdirs, capsys=None):
    code = export.main(["export.py", str(src), str(out), *subdirs])
    return code, capsys.readouterr().out if capsys else ""


def files_in(out):
    return sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file())


def test_copies_exactly_what_read_summary_returns(tmp_path, capsys):
    out = tmp_path / "out"
    code, log = run(SUMMARY, out, capsys=capsys)
    assert code == 0
    assert files_in(out) == ["group_means.tsv", "rounded.csv", "rounded.csv.gz"]
    for name in files_in(out):  # byte-for-byte copies
        assert (out / name).read_bytes() == (SUMMARY / name).read_bytes()
    for name, why in [("with_id.tsv.gz", "sample IDs"), ("unrounded.csv", "age_death"),
                      ("per_person.csv.gz", "one row per person"), ("model.rds.gz", "Supported formats"),
                      ("broken.csv.gz", "not valid gzip")]:
        line = next(l for l in log.splitlines() if l.startswith("skipped") and name in l)
        assert why in line, line
    assert "exported 3 file(s)" in log


def test_matches_read_summary_file_by_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    out = tmp_path / "out"
    run(SUMMARY, out, capsys=capsys)
    returned = {p.name for p in SUMMARY.iterdir() if not server.read_summary("p1", p.name).startswith("Error")}
    assert returned == set(files_in(out))


def test_subfolders_symlinks_and_id_names(tmp_path, capsys):
    src = tmp_path / "summary"
    (src / "alphagenome").mkdir(parents=True)
    (src / "other").mkdir()
    shutil.copy(SUMMARY / "group_means.tsv", src / "alphagenome" / "query.tsv")
    shutil.copy(SUMMARY / "group_means.tsv", src / "alphagenome" / "GTX-0001.tsv")
    shutil.copy(SUMMARY / "group_means.tsv", src / "other" / "x.tsv")
    (src / "alphagenome" / "link.tsv").symlink_to(src / "other" / "x.tsv")
    (src / "alphagenome" / "linkdir").symlink_to(src / "other")
    out = tmp_path / "out"
    code, log = run(src, out, "alphagenome", capsys=capsys)
    assert code == 0
    assert files_in(out) == ["alphagenome/query.tsv"]
    assert "GTX-0001" not in log and "<ID>.tsv: the name" in log
    assert "link.tsv: symlink" in log and "linkdir/: symlink" in log


def test_missing_subfolder_and_paths_outside(tmp_path, capsys):
    code, log = run(SUMMARY, tmp_path / "out", "nope", capsys=capsys)
    assert code == 0 and "missing  nope" in log
    assert run(SUMMARY, tmp_path / "out", "../p1", capsys=capsys)[0] == 2
    assert run(SUMMARY, tmp_path / "out", "/etc", capsys=capsys)[0] == 2


def test_no_id_list_exports_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(server.CTX, "guard", IdGuard(tmp_path / "missing.txt"))
    code, log = run(SUMMARY, tmp_path / "out", capsys=capsys)
    assert code == 1 and not (tmp_path / "out").exists()


def test_overwrites_but_never_deletes_and_replaces_links(tmp_path, capsys):
    out = tmp_path / "out"
    out.mkdir()
    (out / "kept_from_before.csv").write_text("x\n1\n")
    target = tmp_path / "elsewhere.tsv"
    target.write_text("untouched")
    (out / "group_means.tsv").symlink_to(target)
    run(SUMMARY, out, capsys=capsys)
    assert (out / "kept_from_before.csv").exists()
    assert not (out / "group_means.tsv").is_symlink()
    assert (out / "group_means.tsv").read_bytes() == (SUMMARY / "group_means.tsv").read_bytes()
    assert target.read_text() == "untouched"
