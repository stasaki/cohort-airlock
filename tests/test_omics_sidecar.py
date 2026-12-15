"""Omics sidecar tests. The fixtures in tests/data/omics were written by stOmics::save_omics_rds() (version
0.1.0) on synthetic data. See make_fixtures.R there."""

import gzip
import hashlib
import json
import os
import pathlib
import re
import shutil
from pathlib import Path

import pytest

import formats
import server
from airlock_core.guard import IdGuard
from formats import omics_sidecar

DATA = Path(__file__).resolve().parent / "data"
DOC = Path(__file__).resolve().parents[1] / "docs" / "omics-sidecar.md"
FIXTURES = sorted(p.stem for p in (DATA / "omics").glob("*.rds"))


@pytest.fixture
def omics(monkeypatch, tmp_path):
    """A copy of the fixture with the .rds mtime restored (git checkout does not keep mtimes)."""
    root = tmp_path / "data"
    shutil.copytree(DATA / "omics", root / "omics")
    for meta in (root / "omics").glob("*.stats/metadata.json"):
        mtime = json.loads(meta.read_text())["source"]["mtime"]
        os.utime(meta.parent.with_suffix(".rds"), (mtime, mtime))
    omics_sidecar._hash_checked.clear()
    monkeypatch.setattr(server, "DATA_ROOT", root)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    return root / "omics" / "dummy_expr.rds"


def _set_source(rds: Path, **changes):
    meta = rds.with_suffix(".stats") / "metadata.json"
    info = json.loads(meta.read_text())
    info["source"].update(changes)
    meta.write_text(json.dumps(info))


def _sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _replace_keeping_size_and_mtime(rds: Path):
    """Another file of the same size, moved into place with the old modification time (as cp -p / mv would)."""
    st = rds.stat()
    data = bytearray(rds.read_bytes())
    data[-1] ^= 0xFF
    new = rds.with_name("new.tmp")
    new.write_bytes(bytes(data))
    os.utime(new, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.replace(new, rds)


def test_rds_files_use_the_omics_sidecar_handler(omics):
    assert formats.detect(omics).name == "omics_sidecar"


def test_only_canonical_name_is_advertised_and_legacy_option_still_works(omics):
    listed = server.list_formats()
    assert "[omics_sidecar]" in listed and "stomics" not in listed.lower()
    path = "omics/dummy_expr.rds"
    auto = server.describe_file(path)
    assert not auto.startswith("Error")
    for name in ("omics_sidecar", "stomics"):
        assert server.describe_file(path, {"format": name}) == auto
        assert server.value_counts(path, "sample_id", options={"format": name}).startswith("Error: No such column")


def test_writer_independent_overview(omics):
    meta = omics.with_suffix(".stats") / "metadata.json"
    info = json.loads(meta.read_text())
    info["written_by"] = "Example Writer 2.0"
    info["class"] = "AssayMatrix"
    info["strict_check"] = {"passed": True}
    meta.write_text(json.dumps(info))
    out = server.describe_file("omics/dummy_expr.rds")
    assert out.startswith("dummy_expr.rds: omics AssayMatrix, 30 features × 12 samples")
    assert "writer validation: passed" in out
    assert "sidecar: written by Example Writer 2.0" in out
    assert "stomics" not in out.lower() and "GTX" not in out


def test_unsupported_version_reports_format_and_recovery(omics):
    meta = omics.with_suffix(".stats") / "metadata.json"
    info = json.loads(meta.read_text())
    info["format_version"] = 2
    meta.write_text(json.dumps(info))
    out = server.describe_file("omics/dummy_expr.rds")
    assert out.startswith("Error: Unsupported omics sidecar format_version")
    assert "docs/omics-sidecar.md" in out and "stomics" not in out.lower()


def test_overview(omics):
    out = server.describe_file("omics/dummy_expr.rds")
    assert out.startswith("dummy_expr.rds: omics RangedSummarizedExperiment, 30 features × 12 samples, 10 individuals")
    assert "writer validation: passed" in out
    assert "dataset_id: dummy_bulkrnaseq_dlpfc" in out
    assert "data_type: counts" in out
    assert "cluster_assignments [data.frame (3 x 1)]" in out
    assert "values: withheld" in out and "mean=" not in out and "p95=" not in out
    assert "description: Synthetic data for cohort-airlock tests" in out
    assert "samples per individual: 1 → 9 individuals, 3 → <5 individuals" in out


def test_metadata_values_with_ids_are_masked_not_blocked(omics):
    out = server.describe_file("omics/dummy_expr.rds")
    assert "excluded: <ID>_dlpfc" in out
    assert "GTX" not in out and not out.startswith("Error")


@pytest.mark.parametrize("part", ["samples", "sample_qc", "features", "feature_qc"])
def test_parts_hide_id_columns(omics, part):
    out = server.describe_file("omics/dummy_expr.rds", {"part": part})
    assert not out.startswith("Error"), out
    assert "GTX" not in out
    if part in ("sample_qc", "feature_qc"):
        assert "withheld" in out and "mean=" not in out and "p95=" not in out
    if part in ("samples", "sample_qc"):
        assert "- sample_id: ID column (values hidden)" in out
    if part == "samples":
        assert "- individual_id: ID column (values hidden)" in out
        assert "- age_death: numeric" in out


def test_value_counts_on_sample_annotations(omics):
    out = server.value_counts("omics/dummy_expr.rds", "batch")
    assert out.startswith("batch: 12 rows total, 3 categories")
    out = server.value_counts("omics/dummy_expr.rds", "seqnames", options={"part": "features"})
    assert out.startswith("seqnames: 30 rows total")


@pytest.mark.parametrize("column", ["sample_id", "individual_id"])
def test_value_counts_never_counts_id_columns(omics, column):
    assert server.value_counts("omics/dummy_expr.rds", column).startswith("Error: No such column")


def test_missing_sidecar_explains_how_to_fix(omics):
    shutil.rmtree(omics.with_suffix(".stats"))
    out = server.describe_file("omics/dummy_expr.rds")
    assert out.startswith("Error: No omics sidecar") and "docs/omics-sidecar.md" in out


def test_changed_rds_is_refused_as_stale(omics):
    st = omics.stat()
    os.utime(omics, (st.st_atime, st.st_mtime + 60))
    assert "changed after its sidecar" in server.describe_file("omics/dummy_expr.rds")


def test_resized_rds_is_refused_as_stale(omics):
    with open(omics, "ab") as f:
        f.write(b"\0")
    assert "changed after its sidecar" in server.describe_file("omics/dummy_expr.rds")


def test_older_rds_of_the_same_size_is_refused_as_stale(omics):
    """E.g. an older version restored from a backup with its own modification time."""
    st = omics.stat()
    os.utime(omics, (st.st_atime, st.st_mtime - 3600))
    assert "changed after its sidecar" in server.describe_file("omics/dummy_expr.rds")


@pytest.mark.parametrize("shift", [-1.5, 1.5])
def test_modification_time_within_two_seconds_is_current(omics, shift):
    st = omics.stat()
    os.utime(omics, (st.st_atime, st.st_mtime + shift))
    assert server.describe_file("omics/dummy_expr.rds").startswith("dummy_expr.rds: omics")


def test_without_a_hash_same_size_and_time_cannot_be_told_apart(omics):
    """The limit of the size and time check, and the reason for source.sha256."""
    meta = omics.with_suffix(".stats") / "metadata.json"
    info = json.loads(meta.read_text())
    del info["source"]["sha256"]
    meta.write_text(json.dumps(info))
    _replace_keeping_size_and_mtime(omics)
    assert server.describe_file("omics/dummy_expr.rds").startswith("dummy_expr.rds: omics")


@pytest.mark.parametrize("name", FIXTURES)
def test_the_writers_sha256_is_checked(omics, name, monkeypatch):
    """The fixture writer (stOmics 0.1.0) records source.sha256: the fixture passes the content check as written,
    and fails it once the .rds content changes with the same size and modification time."""
    rds = omics.with_name(f"{name}.rds")
    src = json.loads((rds.with_suffix(".stats") / "metadata.json").read_text())["source"]
    assert re.fullmatch(r"[0-9a-f]{64}", src["sha256"]) and src["sha256"] == _sha256(rds)
    hashed = []
    real = omics_sidecar._sha256_matches
    monkeypatch.setattr(omics_sidecar, "_sha256_matches", lambda p, e: hashed.append(p.name) or real(p, e))
    assert server.describe_file(f"omics/{name}.rds").startswith(f"{name}.rds: omics")
    assert hashed == [rds.name]
    st = rds.stat()
    _replace_keeping_size_and_mtime(rds)
    assert (rds.stat().st_size, rds.stat().st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    assert "changed after its sidecar" in server.describe_file(f"omics/{name}.rds")


def test_matching_sha256_is_current(omics):
    _set_source(omics, sha256=_sha256(omics).upper())
    assert server.describe_file("omics/dummy_expr.rds").startswith("dummy_expr.rds: omics")


def test_sha256_catches_a_replacement_with_the_same_size_and_time(omics):
    _set_source(omics, sha256=_sha256(omics))
    assert server.describe_file("omics/dummy_expr.rds").startswith("dummy_expr.rds: omics")
    _replace_keeping_size_and_mtime(omics)
    assert "changed after its sidecar" in server.describe_file("omics/dummy_expr.rds")


@pytest.mark.parametrize("bad", ["", "abc", "z" * 64, 123, ["a"]])
def test_malformed_sha256_is_refused(omics, bad):
    _set_source(omics, sha256=bad)
    assert "changed after its sidecar" in server.describe_file("omics/dummy_expr.rds")


def test_null_sha256_means_no_hash_was_recorded(omics):
    _set_source(omics, sha256=None)
    assert server.describe_file("omics/dummy_expr.rds").startswith("dummy_expr.rds: omics")


def test_sha256_is_computed_once_per_file_version(omics, monkeypatch):
    _set_source(omics, sha256=_sha256(omics))
    calls = []
    real = hashlib.sha256
    monkeypatch.setattr(omics_sidecar.hashlib, "sha256", lambda *a: calls.append(1) or real(*a))
    for _ in range(3):
        server.describe_file("omics/dummy_expr.rds")
        server.describe_file("omics/dummy_expr.rds", {"part": "samples"})
    assert len(calls) == 1
    _replace_keeping_size_and_mtime(omics)  # new inode and ctime: hashed again
    server.describe_file("omics/dummy_expr.rds")
    assert len(calls) == 2


def test_sidecar_removed_while_a_table_is_read(omics, monkeypatch):
    """The writer deletes the old folder before it renames the new one into place."""
    real = omics_sidecar.check_size
    def remove_then_check(f, ctx):
        shutil.rmtree(omics.with_suffix(".stats"), ignore_errors=True)
        return real(f, ctx)
    monkeypatch.setattr(omics_sidecar, "check_size", remove_then_check)
    for opts in ({}, {"part": "features"}):
        out = server.describe_file("omics/dummy_expr.rds", opts)
        assert out.startswith("Error: No omics sidecar") and "docs/omics-sidecar.md" in out, out
    out = server.value_counts("omics/dummy_expr.rds", "batch")
    assert out.startswith("Error: No omics sidecar") and "docs/omics-sidecar.md" in out, out


def test_sidecar_removed_while_metadata_is_read(omics, monkeypatch):
    real = pathlib.Path.read_text
    def remove_then_read(self, *a, **k):
        if self.name == "metadata.json":
            shutil.rmtree(self.parent, ignore_errors=True)
        return real(self, *a, **k)
    monkeypatch.setattr(pathlib.Path, "read_text", remove_then_read)
    out = server.describe_file("omics/dummy_expr.rds")
    assert out.startswith("Error: No omics sidecar") and "docs/omics-sidecar.md" in out, out


def test_sidecar_replaced_by_an_unreadable_table(omics):
    (omics.with_suffix(".stats") / "colData.tsv.gz").write_bytes(b"\x1f\x8b\x08not gzip")
    out = server.describe_file("omics/dummy_expr.rds", {"part": "samples"})
    assert out.startswith("Error: The sidecar's colData.tsv.gz could not be read") and "docs/omics-sidecar.md" in out


def test_plain_se_from_the_writer(omics):
    """No ranges, no individual_id (n_individuals null), no metadata (fields and other are {})."""
    out = server.describe_file("omics/plain_se.rds")
    assert out.startswith("plain_se.rds: omics SummarizedExperiment, 8 features × 6 samples\n")
    assert 'writer validation: failed: Missing required metadata fields: "dataset_id", "label",' in out
    assert "\nmetadata: none\n" in out
    assert "assays: counts (summarized: counts)" in out
    assert "samples per individual" not in out and "GTX" not in out
    assert server.describe_file("omics/plain_se.rds", {"part": "features"}).startswith(
        "plain_se.rds [features]: 8 rows × 1 columns")


def test_all_missing_values_from_the_writer(omics):
    out = server.describe_file("omics/all_missing.rds")
    assert "values: withheld" in out and "mean=" not in out
    assert "not shown (not a single value): qc_version [logical (length 1)], thresholds [numeric (length 3)]" in out
    assert "samples per individual: 1 → <5 individuals" in out
    out = server.describe_file("omics/all_missing.rds", {"part": "feature_qc"})
    assert "- mean: numeric missing=1 unique=0 withheld" in out


def test_unknown_part_is_refused(omics):
    assert "Unknown part" in server.describe_file("omics/dummy_expr.rds", {"part": "matrix"})


def _doc_table(heading: str) -> list[list[str]]:
    section = DOC.read_text().split(heading, 1)[1].split("\n## ", 1)[0]
    rows = [r.strip().strip("|").split(" | ") for r in section.splitlines() if r.startswith("| `")]
    return [[c.strip() for c in r] for r in rows]


def _documented_keys() -> dict[str, str]:
    keys = {}
    for names, typ, _ in _doc_table("## metadata.json"):
        for k in re.findall(r"`([^`]+)`", names):
            keys[k] = typ
    return keys


def _type_ok(v, typ: str) -> bool:
    base = typ.split(",")[0]
    if v is None:
        return "or null" in typ
    return {"integer": isinstance(v, int) and not isinstance(v, bool),
            "number": isinstance(v, (int, float)) and not isinstance(v, bool),
            "string": isinstance(v, str), "boolean": isinstance(v, bool), "object": isinstance(v, dict),
            "list of strings": isinstance(v, list) and all(isinstance(x, str) for x in v)}[base]


@pytest.mark.parametrize("name", FIXTURES)
def test_fixtures_written_by_stomics_match_the_documented_format(name):
    """Every key the writer wrote is documented with its type, every required key is there, and every table has
    its documented required columns (ID column first) and, for the QC tables, exactly the documented columns."""
    d = DATA / "omics" / f"{name}.stats"
    info = json.loads((d / "metadata.json").read_text())
    doc = _documented_keys()
    flat = {}
    for k, v in info.items():
        if k in ("source", "strict_check", "values"):
            flat.update({f"{k}.{kk}": vv for kk, vv in v.items()})
        elif k == "metadata":
            flat.update({f"metadata.{kk}": vv for kk, vv in v.items()})
        else:
            flat[k] = v
    assert not set(flat) - set(doc), f"undocumented keys: {set(flat) - set(doc)}"
    required = {k for k, typ in doc.items() if "optional" not in typ}
    assert not required - set(flat), f"missing keys: {required - set(flat)}"
    for k, v in flat.items():
        assert _type_ok(v, doc[k]), (k, v, doc[k])
    assert all(isinstance(v, (str, int, float, bool)) for v in info["metadata"]["fields"].values())
    assert all(isinstance(v, str) for v in info["metadata"]["other"].values())
    assert info["source"]["file"] == f"{name}.rds"

    for fname, required_cols, other in _doc_table("## Tables"):
        fname = fname.strip("`")
        header = gzip.decompress((d / fname).read_bytes()).decode().splitlines()[0].split("\t")
        req = re.findall(r"`([^`]+)`", required_cols)
        assert header[0] == req[0] and set(req) <= set(header), (fname, header)
        if fname.endswith("_qc.tsv.gz"):
            assert header == req + re.findall(r"`([^`]+)`", other), (fname, header)


def test_logical_and_numeric_metadata_fields(omics):
    out = server.describe_file("omics/all_missing.rds")
    assert "  n_batches: 2\n" in out and "  scale: 0.25\n" in out and "  normalized: false\n" in out
