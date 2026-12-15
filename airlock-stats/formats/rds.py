"""R data frames saved as .rds (e.g. phenotype tables), read with pyreadr, or rdata when pyreadr cannot.

A .rds that has an omics sidecar (<name>.stats/) goes to the omics_sidecar handler instead.
pyreadr (librdata) reads data frames, matrices and vectors and keeps dates as dates, but fails on
some files (e.g. list columns); rdata (pure Python) is then tried. R lists and S4 objects are refused.
List columns are dropped and named in the summary.
Row names (often sample IDs) are dropped and never shown. The summary is the same as
for text tables (common.describe_dataframe): ID columns hidden, no min/max, frequencies
below ctx.min_cell suppressed.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pandas as pd

from common import Context, check_size
from formats import COLUMNS_OPTION, Format, describe_table, register
from airlock_core.guard import UserError

NOT_A_TABLE = ("No omics sidecar (<name>.stats/) next to this .rds file, and it could not be read as a data frame. "
               "For omics data, create the sidecar on the real-data side using docs/omics-sidecar.md. "
               "For an R list or S4 object, save the data frame you need separately with saveRDS().")


def match(p: Path) -> bool:
    return p.suffix.lower() == ".rds" and not p.with_suffix(".stats").is_dir()


def _read(p: Path) -> pd.DataFrame | None:
    import pyreadr
    import rdata
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # both warn (with no data) about skipped objects or unknown R classes
        try:
            df = next(iter(pyreadr.read_r(str(p)).values()), None)
            if isinstance(df, pd.DataFrame):
                return df
        except Exception:  # librdata: "unsupported features"; fall back to rdata
            pass
        try:
            obj = rdata.read_rds(p)
        except Exception:  # error messages are about the file structure, but keep them out of the output anyway
            return None
    return obj if isinstance(obj, pd.DataFrame) else None


def _is_list_cell(v) -> bool:
    return isinstance(v, (list, tuple, dict, set)) or hasattr(v, "shape")


def load_table(p: Path, ctx: Context, opts: dict) -> pd.DataFrame:
    check_size(p, ctx)
    df = _read(p)
    if df is None:
        raise UserError(NOT_A_TABLE)
    df = df.reset_index(drop=True)
    lists = [c for c in df.columns if df[c].dtype == object and df[c].dropna().head(200).map(_is_list_cell).any()]
    df = df.drop(columns=lists)
    df.attrs["list_columns"] = lists
    return df


def describe(p: Path, ctx: Context, opts: dict) -> str:
    df = load_table(p, ctx, opts)
    out = describe_table(df, ctx, ctx.guard.mask(p.name), opts)
    lists = df.attrs.get("list_columns") or []
    if lists:
        out += "\nList columns (not summarized): " + ", ".join(ctx.guard.mask(str(c)) for c in lists)
    return out


register(Format(
    name="rds",
    description="R data frames saved with saveRDS() (.rds, e.g. phenotype tables). Row names are not shown. "
                ".rds files with an omics sidecar use the omics_sidecar format instead.",
    match=match,
    describe=describe,
    load_table=load_table,
    options={"columns": COLUMNS_OPTION},
))
