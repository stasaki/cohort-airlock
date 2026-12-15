"""File metadata: times in list_files, file_info (size, times, symlinks, sha256), file info in describe_file errors.

Built in tmp_path from copies of tests/data, with set modification times and symlinks.
"""

import hashlib
import os
import shutil
import time
from pathlib import Path

import pytest

import fileinfo
import server
from airlock_core.guard import IdGuard

DATA = Path(__file__).resolve().parent / "data"
OLD = time.mktime((2026, 3, 19, 10, 0, 0, 0, 0, -1))
NEW = time.mktime((2026, 11, 20, 9, 12, 3, 0, 0, -1))  # not today: files made by the test have today's date


def day(t: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(t))


@pytest.fixture
def root(tmp_path):
    r = (tmp_path / "data").resolve()
    norm = r / "DNA/ds/results/normalized"
    check = r / "DNA/ds/results/_identity_check/normalized"
    norm.mkdir(parents=True)
    check.mkdir(parents=True)
    shutil.copy(DATA / "pheno/pheno.rds", norm / "genebody.rds")
    shutil.copy(DATA / "pheno/pheno.rds", check / "genebody.rds")
    shutil.copy(DATA / "pheno/a_list.rds", norm / "other.rds")
    (norm / "plot.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 100)
    for i, t in ((1, OLD), (2, NEW)):
        f = r / f"DNA/ds/results/GTX-000{i}.txt"
        f.write_text("x\n")
        os.utime(f, (t, t))
    os.utime(norm / "other.rds", (OLD, OLD))
    os.utime(check / "genebody.rds", (OLD, OLD))
    os.utime(norm / "plot.png", (OLD, OLD))
    os.utime(norm / "genebody.rds", (NEW, NEW))
    # a project folder that links to the dataset, as projects/<p>/data does
    proj = r / "projects/p1"
    proj.mkdir(parents=True)
    (proj / "data").symlink_to("../../DNA/ds/results/normalized")
    (proj / "genebody.rds").symlink_to("../../DNA/ds/results/normalized/genebody.rds")
    (proj / "GTX-0003.rds").symlink_to("../../DNA/ds/results/normalized/genebody.rds")
    (proj / "id_link.rds").symlink_to("../../DNA/ds/results/GTX-0001.txt")
    (proj / "broken.rds").symlink_to("/nowhere/x.rds")
    for d in (norm, check, check.parent, norm.parent, r / "DNA/ds", r / "DNA"):
        os.utime(d, (OLD, OLD))
    return r


@pytest.fixture
def srv(monkeypatch, tmp_path, root):
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "DOCS_FILE", str(tmp_path / "no_docs.txt"))
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    return server


def line_of(out: str, name: str) -> str:
    return next(line for line in out.splitlines() if line.split()[1:2] == [name])


# ---------------------------------------------------------------- list_files
def test_list_files_shows_modification_times(srv):
    out = srv.list_files("DNA/ds/results", recursive=True)
    assert day(NEW) in line_of(out, "normalized/genebody.rds")
    assert day(OLD) in line_of(out, "normalized/other.rds")
    assert "[unsupported]" in line_of(out, "normalized/plot.png")


def test_folder_time_is_the_newest_inside(srv):
    out = srv.list_files("DNA")
    assert day(NEW) in line_of(out, "ds/")
    assert day(OLD) in line_of(srv.list_files("DNA/ds/results"), "_identity_check/")


def test_grouped_names_show_a_range_and_no_ids(srv):
    out = srv.list_files("DNA/ds/results")
    grouped = line_of(out, "<ID>.txt")
    assert "×2" in grouped and f"{day(OLD)}" in grouped and f"– {day(NEW)}" in grouped
    assert "GTX" not in out


def test_sort_by_mtime_puts_the_newest_first(srv):
    names = [line.split()[1] for line in srv.list_files("DNA/ds/results/normalized", sort="mtime").splitlines()[1:]]
    assert names.index("other.rds") > names.index("genebody.rds")
    assert srv.list_files("DNA", sort="size").startswith("Error: sort must be")


def test_links_are_marked_and_broken_links_do_not_break_the_listing(srv):
    out = srv.list_files("projects/p1")
    assert "link" in line_of(out, "data/")
    assert "rds, link" in line_of(out, "genebody.rds") and day(NEW) in line_of(out, "genebody.rds")
    assert "broken link" in line_of(out, "broken.rds")
    assert "<ID>.rds" in out and "GTX" not in out


# ---------------------------------------------------------------- file_info
def test_file_info_gives_exact_size_and_times(srv, root):
    out = srv.file_info("DNA/ds/results/normalized/genebody.rds")
    size = (root / "DNA/ds/results/normalized/genebody.rds").stat().st_size
    assert f"size: {size} bytes" in out
    assert f"modified (mtime): {day(NEW)}" in out and "changed (ctime):" in out
    assert "symlink" not in out and "sha256" not in out


def test_file_info_works_for_unsupported_files(srv):
    assert "size: 108 bytes" in srv.file_info("DNA/ds/results/normalized/plot.png")


def test_checksum_tells_identical_files_apart(srv, root):
    a = srv.file_info("DNA/ds/results/normalized/genebody.rds", checksum=True)
    b = srv.file_info("DNA/ds/results/_identity_check/normalized/genebody.rds", checksum=True)
    c = srv.file_info("DNA/ds/results/normalized/other.rds", checksum=True)
    sha = lambda out: next(line for line in out.splitlines() if line.startswith("sha256: "))
    assert sha(a) == sha(b) != sha(c)
    expected = hashlib.sha256((root / "DNA/ds/results/normalized/genebody.rds").read_bytes()).hexdigest()
    assert sha(a) == f"sha256: {expected}"


def test_same_as_compares_contents_without_printing_a_hash(srv):
    out = srv.file_info("projects/p1/data/genebody.rds", same_as="DNA/ds/results/_identity_check/normalized/genebody.rds")
    assert out.endswith("same contents as DNA/ds/results/_identity_check/normalized/genebody.rds: yes")
    assert "sha256" not in out
    out = srv.file_info("DNA/ds/results/normalized/genebody.rds", same_as="DNA/ds/results/normalized/other.rds")
    assert out.endswith("no (sizes differ)")
    assert "GTX" not in srv.file_info("DNA/ds/results/GTX-0001.txt", same_as="DNA/ds/results/GTX-0002.txt")
    assert "not folders" in srv.file_info("DNA/ds", same_as="DNA/ds/results/GTX-0001.txt")


def test_checksum_size_limit(srv, monkeypatch):
    monkeypatch.setattr(server, "MAX_CHECKSUM_GB", 1e-9)
    assert "too large for a checksum" in srv.file_info("DNA/ds/results/normalized/genebody.rds", checksum=True)


def test_symlink_shows_its_target_relative_to_data_root(srv):
    out = srv.file_info("projects/p1/genebody.rds")
    assert "symlink to: DNA/ds/results/normalized/genebody.rds" in out
    assert f"modified (mtime): {day(NEW)}" in out  # the target's time
    assert str(server.DATA_ROOT) not in out


def test_path_through_a_linked_folder_shows_the_real_path(srv):
    out = srv.file_info("projects/p1/data/genebody.rds")
    assert "inside a linked folder; real path: DNA/ds/results/normalized/genebody.rds" in out


def test_ids_are_masked_in_link_names_and_targets(srv):
    assert "GTX" not in srv.file_info("projects/p1/GTX-0003.rds")
    out = srv.file_info("projects/p1/id_link.rds")
    assert "symlink to: DNA/ds/results/<ID>.txt" in out and "GTX" not in out


def test_file_info_on_a_folder(srv):
    out = srv.file_info("DNA/ds")
    assert "type: folder" in out and f"newest inside: {day(NEW)}" in out
    assert "not available for folders" in srv.file_info("DNA/ds", checksum=True)


def test_file_info_refuses_paths_outside_and_dotdot_tricks(srv):
    assert srv.file_info("../x").startswith("Error: Cannot access paths outside")
    assert srv.file_info("projects/p1/broken.rds").startswith("Error")
    assert srv.file_info("projects/p1/data/../genebody.rds").startswith("Error")


# ---------------------------------------------------------------- describe_file
def test_describe_file_errors_include_file_info(srv):
    out = srv.describe_file("projects/p1/data/other.rds")
    assert out.startswith("Error: No omics sidecar")
    assert "File info:" in out and "size: " in out and f"modified (mtime): {day(OLD)}" in out
    assert "inside a linked folder; real path: DNA/ds/results/normalized/other.rds" in out
    out = srv.describe_file("DNA/ds/results/normalized/plot.png")
    assert out.startswith("Error: Unsupported format") and "size: 108 bytes" in out


def test_newest_stops_at_the_entry_limit(root):
    t, complete = fileinfo.Newest(limit=1)(root / "DNA/ds/results")
    assert not complete
    assert fileinfo.fmt_range([OLD, t], partial=True).count("≥") == 1
