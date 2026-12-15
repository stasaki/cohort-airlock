"""Describe an omics .rds using its companion <name>.stats/ folder.

Any writer can produce the version 1 metadata and four tables in docs/omics-sidecar.md.
This handler checks the source file without deserializing its R objects.

Staleness: the .rds must have the recorded size and a modification time within 2 s of the
recorded one (an older or a newer file is refused). When the sidecar also records
source.sha256 (not null), the .rds content must match it; the hash is computed once per file version
(path, inode, size, mtime, ctime) per server process, so repeated calls stay cheap.
If a writer replaces the folder during a read, report a missing or unreadable sidecar.

The sidecar holds sample IDs (it sits next to the real data), so everything shown here
goes through the same rules as other handlers: ID columns are never shown, metadata values
are masked, and frequencies below ctx.min_cell are suppressed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import zlib
from pathlib import Path

import pandas as pd

from common import Context, check_size, describe_dataframe, small
from formats import Format, register
from airlock_core.guard import UserError

PARTS = {
    "samples": "colData.tsv.gz",
    "sample_qc": "sample_qc.tsv.gz",
    "features": "rowData.tsv.gz",
    "feature_qc": "feature_qc.tsv.gz",
}
ID_COLUMNS = frozenset({"sample_id", "individual_id"})
MTIME_TOLERANCE_S = 2.0
SHA256 = re.compile(r"[0-9a-fA-F]{64}")
HASH_CHUNK = 1 << 20
MAX_CACHED_HASHES = 4096
MAX_TEXT = 300
HOW_TO_FIX = ("Regenerate <name>.stats/ from the current .rds on the real-data side "
              "using the version 1 format in docs/omics-sidecar.md.")


def match(p: Path) -> bool:
    """A .rds with a <name>.stats/ sidecar folder; other .rds files go to the rds handler (formats/rds.py)."""
    return p.suffix.lower() == ".rds" and p.with_suffix(".stats").is_dir()


def _with_id_columns(ctx: Context) -> Context:
    return dataclasses.replace(ctx, id_columns=ctx.id_columns | ID_COLUMNS)


NO_SIDECAR = "No omics sidecar (<name>.stats/) next to this .rds file, so it cannot be described. " + HOW_TO_FIX
STALE = "The .rds file changed after its sidecar was written, so the sidecar may be out of date. " + HOW_TO_FIX
# Errors from a sidecar file that disappears or is replaced while it is read
READ_ERRORS = (OSError, EOFError, zlib.error, pd.errors.ParserError, pd.errors.EmptyDataError, UnicodeDecodeError)

# (path, device, inode, size, mtime, ctime, expected hash) -> whether the content matched
_hash_checked: dict[tuple, bool] = {}


def _sha256_matches(p: Path, expected: str) -> bool:
    def key(st: os.stat_result) -> tuple:
        return (str(p), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, expected.lower())
    k = key(p.stat())
    if k in _hash_checked:
        return _hash_checked[k]
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(HASH_CHUNK):
            h.update(chunk)
    matches = h.hexdigest() == expected.lower()
    if key(p.stat()) == k:  # not cached if the file changed while it was hashed
        if len(_hash_checked) >= MAX_CACHED_HASHES:
            _hash_checked.clear()
        _hash_checked[k] = matches
    return matches


def _is_stale(p: Path, src: dict) -> bool:
    st = p.stat()
    try:
        if int(src["size"]) != st.st_size or abs(st.st_mtime - float(src["mtime"])) > MTIME_TOLERANCE_S:
            return True
    except (KeyError, TypeError, ValueError):
        return True
    sha = src.get("sha256")  # optional; absent or null when the writer records no content hash
    if sha is not None:
        return not (isinstance(sha, str) and SHA256.fullmatch(sha) and _sha256_matches(p, sha))
    return False


def _sidecar(p: Path) -> tuple[Path, dict]:
    d = p.with_suffix(".stats")
    meta = d / "metadata.json"
    if not meta.is_file():
        raise UserError(NO_SIDECAR)
    try:
        text = meta.read_text()
    except FileNotFoundError:  # the writer is replacing the sidecar
        raise UserError(NO_SIDECAR) from None
    except READ_ERRORS:
        raise UserError("The sidecar's metadata.json could not be read. " + HOW_TO_FIX) from None
    try:
        info = json.loads(text)
    except ValueError:
        raise UserError("The sidecar's metadata.json could not be parsed. " + HOW_TO_FIX) from None
    if not isinstance(info, dict):
        raise UserError("The sidecar's metadata.json could not be parsed. " + HOW_TO_FIX)
    if info.get("format_version") != 1:
        raise UserError("Unsupported omics sidecar format_version. Expected 1. " + HOW_TO_FIX)
    src = info.get("source")
    if _is_stale(p, src if isinstance(src, dict) else {}):
        raise UserError(STALE)
    return d, info


def _read_part(d: Path, part: str, ctx: Context) -> pd.DataFrame:
    if part not in PARTS:
        raise UserError(f"Unknown part {part!r}. Choose one of: {', '.join(PARTS)}.")
    f = d / PARTS[part]
    if not d.is_dir():  # the writer is replacing the sidecar
        raise UserError(NO_SIDECAR)
    if not f.is_file():
        raise UserError(f"The sidecar has no {PARTS[part]}. " + HOW_TO_FIX)
    try:
        check_size(f, ctx)
        return pd.read_csv(f, sep="\t", compression="gzip", low_memory=False)
    except READ_ERRORS:
        if not d.is_dir():
            raise UserError(NO_SIDECAR) from None
        raise UserError(f"The sidecar's {PARTS[part]} could not be read. " + HOW_TO_FIX) from None


def _text(s, ctx: Context) -> str:
    s = ctx.guard.mask(" ".join(str(s).split()))
    return s if len(s) <= MAX_TEXT else s[:MAX_TEXT] + "…"


def load_table(p: Path, ctx: Context, opts: dict) -> pd.DataFrame:
    """For value_counts. ID columns are dropped so their values can never be counted."""
    d, _ = _sidecar(p)
    df = _read_part(d, opts.get("part", "samples"), ctx)
    return df.drop(columns=[c for c in df.columns if str(c).lower() in ID_COLUMNS])


def describe(p: Path, ctx: Context, opts: dict) -> str:
    d, info = _sidecar(p)
    ctx = _with_id_columns(ctx)
    name = ctx.guard.mask(p.name)
    if opts.get("part"):
        part = opts["part"]
        # v1 QC tables do not carry per-statistic contributor sets. A large
        # feature count alone must not authorize release of individual measurements.
        return describe_dataframe(_read_part(d, part, ctx), ctx, f"{name} [{part}]",
                                  withhold_numeric=part in {"feature_qc", "sample_qc"})

    n_ind = info.get("n_individuals")
    lines = [f"{name}: omics {_text(info.get('class', 'object'), ctx)}, {info.get('n_features')} features × "
             f"{info.get('n_samples')} samples" + (f", {n_ind} individuals" if n_ind is not None else "")]

    strict = info.get("strict_check") or {}
    if strict.get("passed"):
        lines.append("writer validation: passed"
                     + ("" if strict.get("gene_ids", True) else " without gene ID checks"))
    else:
        lines.append(f"writer validation: failed: {_text(strict.get('message', 'unknown reason'), ctx)}")

    meta = info.get("metadata") or {}
    lines.append("metadata:" if meta.get("fields") or meta.get("other") else "metadata: none")
    for k, v in (meta.get("fields") or {}).items():
        v = json.dumps(v) if isinstance(v, bool) else v  # true/false, not Python's True/False
        lines.append(f"  {_text(k, ctx)}: {_text(v, ctx)}")
    if meta.get("other"):
        lines.append("  not shown (not a single value): "
                     + ", ".join(f"{_text(k, ctx)} [{_text(v, ctx)}]" for k, v in meta["other"].items()))

    lines.append(f"assays: {', '.join(_text(a, ctx) for a in info.get('assays', []))}"
                 f" (summarized: {_text(info.get('assay_name'), ctx)})")
    # The real matrix is not loaded. v1 reports a global missing rate, not
    # the number of distinct samples contributing finite measurements.
    lines.append("values: withheld (version 1 lacks contributor counts)")

    if n_ind is not None:
        cd = _read_part(d, "samples", ctx)
        if "individual_id" in cd.columns:
            per_ind = cd["individual_id"].dropna().astype(str).value_counts().value_counts().sort_index()
            lines.append("samples per individual: " + ", ".join(
                f"{k} → {small(int(n), ctx)} individuals" for k, n in per_ind.items()))

    lines.append(f"sidecar: written by {_text(info.get('written_by', '?'), ctx)} at {_text(info.get('written_at', '?'), ctx)}")
    lines.append('More detail: describe_file with options {"part": "samples" | "sample_qc" | "features" | "feature_qc"}. '
                 'value_counts reads the same parts (default "samples"); sample_id and individual_id are not available.')
    return "\n".join(lines)


register(Format(
    name="omics_sidecar",
    aliases=("stomics",),
    description="Omics datasets (.rds) with a <name>.stats/ sidecar. Reads metadata and summary tables "
                "from a current version 1 sidecar.",
    match=match,
    describe=describe,
    load_table=load_table,
    options={
        "part": "samples, sample_qc, features, or feature_qc. "
                "describe_file without part gives the overview; value_counts defaults to samples.",
    },
    priority=10,
))
