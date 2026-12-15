"""Shared helpers for the genetics handlers (PLINK 1/2, VCF, BAM/CRAM, FASTQ).

Not a handler itself: files starting with "_" are not auto-loaded by formats/__init__.py.
"""

from __future__ import annotations

import re
from collections import Counter

import numpy as np
import pandas as pd

from common import WITHHELD, Context, contributor_ids, numeric_summary, sig, small
from airlock_core.guard import UserError


def int_option(opts: dict, key: str, default: int, maximum: int) -> int:
    raw = opts.get(key)
    if raw is None or raw == "":
        return default
    try:
        n = int(str(raw))
    except ValueError:
        raise UserError(f"Option {key} must be a whole number.") from None
    if not 1 <= n <= maximum:
        raise UserError(f"Option {key} must be between 1 and {maximum}.")
    return n


def bool_option(opts: dict, key: str) -> bool:
    return str(opts.get(key, "")).strip().lower() in {"1", "true", "yes"}


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(s).lower().removeprefix("chr"))]


def counts_line(label: str, counts: Counter | dict, ctx: Context | None = None, limit: int = 30) -> str:
    """'label: a=1, b=2'. Pass ctx when the counts are people, so small counts are suppressed."""
    items = sorted(counts.items(), key=lambda kv: _natural_key(kv[0]))
    shown = items[:limit]
    fmt = (lambda n: small(int(n), ctx)) if ctx else (lambda n: str(int(n)))
    text = ", ".join(f"{k}={fmt(n)}" for k, n in shown)
    if len(items) > limit:
        rest = sum(n for _, n in items[limit:])
        text += f", … {len(items) - limit} more ({fmt(rest)} total)"
    return f"{label}: {text if text else 'none'}"


def evenly_spaced(n_total: int, n_pick: int) -> np.ndarray:
    if n_total <= n_pick:
        return np.arange(n_total)
    return np.unique(np.linspace(0, n_total - 1, n_pick).round().astype(np.int64))


def sampled_variants(n_picked: int, n_total: int) -> str:
    return "all" if n_picked == n_total else f"{n_picked} evenly spaced of {n_total}"


def genotype_lines(dosage: np.ndarray, how: str, ctx: Context, sample_ids, allele: str = "ALT") -> list[str]:
    """Summaries of a variants × samples matrix of allele counts (0/1/2, NaN = missing).

    how describes which variants these are (e.g. "all", "500 evenly spaced of 10000").
    Only distributions are returned: per-variant call rate and allele frequency,
    per-sample call rate and heterozygosity. Never a single sample's value.
    """
    n_var, n_samp = dosage.shape
    if n_var == 0 or n_samp == 0:
        return ["genotypes: none to summarize"]
    heading = f"genotypes ({how} variants × {n_samp} samples):"
    ids = contributor_ids(pd.Series(sample_ids, dtype="string"))
    called = np.isfinite(dosage)
    n_called_var = called.sum(axis=1)
    # Both axes matter. Many variants do not establish support for a sample statistic,
    # and a stratum with sparse calls cannot borrow support from other variants.
    if (len(ids) != n_samp or ids.isna().any() or ids.nunique() != n_samp
            or n_var < ctx.numeric_minimum or (n_called_var < ctx.numeric_minimum).any()):
        return [heading, "  " + WITHHELD]
    with np.errstate(invalid="ignore", divide="ignore"):
        af = np.nansum(dosage, axis=1) / (2 * n_called_var)
        maf = np.minimum(af, 1 - af)
        het = np.where(called, dosage == 1, False).sum(axis=0) / called.sum(axis=0)
    m = maf[~np.isnan(maf)]
    bins = {
        "monomorphic": int((m == 0).sum()),
        "MAF<1%": int(((m > 0) & (m < 0.01)).sum()),
        "MAF 1-5%": int(((m >= 0.01) & (m < 0.05)).sum()),
        "MAF>=5%": int((m >= 0.05).sum()),
        "no calls": int(np.isnan(maf).sum()),
    }
    return [
        heading,
        f"  variant call rate: {numeric_summary(pd.Series(n_called_var / n_samp), ctx)}",
        f"  {allele} allele frequency: {numeric_summary(pd.Series(af), ctx)}",
        "  minor allele frequency classes: " + ", ".join(f"{k}={v}" for k, v in bins.items()),
        f"  sample call rate: {numeric_summary(pd.Series(called.mean(axis=0)), ctx)}",
        f"  sample heterozygosity: {numeric_summary(pd.Series(het), ctx)}",
    ]


def variant_type(ref: str, alts: list[str]) -> str:
    alts = [a for a in alts if a not in (".", "*", "")]
    if not alts:
        return "no ALT"
    if any(a.startswith("<") or "[" in a or "]" in a for a in alts):
        return "symbolic/SV"
    if len(alts) > 1:
        return "multiallelic"
    a = alts[0]
    if len(ref) == 1 and len(a) == 1:
        return "SNV"
    if len(ref) == len(a):
        return "MNV"
    return "indel"


def variant_table_lines(chrom: pd.Series, pos: pd.Series, ids: pd.Series, ref: pd.Series, alt: pd.Series) -> list[str]:
    """Counts by chromosome and type, plus duplicate/missing ID checks, for a variant table."""
    types = Counter(variant_type(r, str(a).split(",")) for r, a in zip(ref.astype(str), alt.astype(str)))
    ids = ids.astype(str)
    named = ids[~ids.isin([".", ""])]
    return [
        counts_line("by chromosome", Counter(chrom.astype(str))),
        counts_line("by type", types),
        f"variant IDs: missing={int(len(ids) - len(named))} duplicated={int(named.duplicated().sum())}; "
        f"duplicated positions={int(pd.DataFrame({'c': chrom.astype(str), 'p': pos}).duplicated().sum())}",
    ]


def mean_line(ctx: Context, label: str, values) -> str:
    v = pd.Series(values, dtype="float64")
    return f"{label}: {numeric_summary(v, ctx)}" if len(v) else f"{label}: none"


def frac(n: int, d: int) -> str:
    return sig(n / d) if d else "NA"
