"""Tabular text (csv/tsv/txt/bed, optionally compressed) and parquet."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from common import Context, check_size
from formats import COLUMNS_OPTION, Format, base_suffix, describe_table, register
from airlock_core.guard import UserError

SEP_BY_EXT = {".csv": ",", ".tsv": "\t", ".txt": "\t", ".bed": "\t"}
SEP_ALIASES = {"tab": "\t", "\\t": "\t", "comma": ",", "space": " ", "whitespace": r"\s+"}


def _is_plink_bed(p: Path) -> bool:
    """PLINK .bed files are binary (start with 0x6c 0x1b). Distinguish them from UCSC-format BED."""
    if p.suffix.lower() != ".bed":
        return False
    with open(p, "rb") as f:
        return f.read(2) == b"\x6c\x1b"


def match(p: Path) -> bool:
    ext = base_suffix(p)
    if ext == ".parquet":
        return True
    return ext in SEP_BY_EXT and not _is_plink_bed(p)


def load_table(p: Path, ctx: Context, opts: dict) -> pd.DataFrame:
    check_size(p, ctx)
    if base_suffix(p) == ".parquet":
        return pd.read_parquet(p)
    if _is_plink_bed(p):
        raise UserError("PLINK binary .bed files cannot be read as tables.")
    sep = opts.get("sep") or SEP_BY_EXT.get(base_suffix(p))
    if sep is None:
        raise UserError('Could not detect the delimiter. Specify one in options, e.g. {"sep": "tab"}.')
    sep = SEP_ALIASES.get(sep, sep)
    kw = {"sep": sep, "compression": "infer", "low_memory": False}
    if sep == r"\s+":
        kw.pop("low_memory")
    if opts.get("comment"):
        kw["comment"] = opts["comment"]
    if opts.get("_as_text"):  # shape_counts: every cell as written ("007", "1e-05", "NA", "")
        kw.update(dtype=str, keep_default_na=False)
    if str(opts.get("header", "")).lower() == "none":
        df = pd.read_csv(p, header=None, **kw)
        df.columns = [f"col{i + 1}" for i in range(df.shape[1])]
        return df
    if base_suffix(p) == ".bed" and "sep" not in opts:
        return _load_bed(p, kw)
    return pd.read_csv(p, **kw)


BED_COLUMNS = ["chrom", "start", "end", "name", "score", "strand", "thickStart", "thickEnd",
               "itemRgb", "blockCount", "blockSizes", "blockStarts"]


def _load_bed(p: Path, kw: dict) -> pd.DataFrame:
    """BED with a '#chr ...' header (e.g. tensorQTL phenotype BED) or plain headerless BED.

    Leading track/browser lines are skipped; a derived 'length' column (end - start) is added.
    """
    import gzip
    with open(p, "rb") as f:
        opener = gzip.open if f.read(2) == b"\x1f\x8b" else open
    skip, first = 0, ""
    with opener(p, "rt") as f:
        for line in f:
            if line.startswith(("track", "browser")) or not line.strip():
                skip += 1
                continue
            first = line
            break
    fields = first.rstrip("\n").split("\t")
    if first.startswith("#"):
        df = pd.read_csv(p, skiprows=skip, **kw)
        df = df.rename(columns={df.columns[0]: str(df.columns[0]).lstrip("#")})
        start, end = df.columns[1], df.columns[2]
    elif len(fields) >= 3 and fields[1].strip().isdigit():
        df = pd.read_csv(p, skiprows=skip, header=None, **kw)
        df.columns = BED_COLUMNS[: df.shape[1]] + [f"col{i + 1}" for i in range(len(BED_COLUMNS), df.shape[1])]
        start, end = "start", "end"
    else:
        return pd.read_csv(p, skiprows=skip, **kw)
    s, e = pd.to_numeric(df[start], errors="coerce"), pd.to_numeric(df[end], errors="coerce")
    if s.notna().all() and e.notna().all() and "length" not in df.columns:
        df.insert(3, "length", e - s)
    return df


def describe(p: Path, ctx: Context, opts: dict) -> str:
    # Opening the raw sidecar table must not bypass the omics handler's QC restriction.
    qc = p.parent.name.endswith(".stats") and p.name in {"feature_qc.tsv.gz", "sample_qc.tsv.gz"}
    return describe_table(load_table(p, ctx, opts), ctx, ctx.guard.mask(p.name), opts, withhold_numeric=qc)


register(Format(
    name="table",
    description="Tabular text (csv/tsv/txt/bed, optionally compressed with .gz etc.) and parquet. Also covers tensorQTL-style expression BED files.",
    match=match,
    describe=describe,
    load_table=load_table,
    options={
        "sep": "Delimiter: tab / comma / space / whitespace, or any character",
        "header": "Set to none to treat the first line as data and name the columns col1, col2, …",
        "comment": "Ignore lines starting with this character (e.g. #)",
        "columns": COLUMNS_OPTION,
    },
))
