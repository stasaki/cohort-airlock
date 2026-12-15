"""Shared tools for handlers: passing settings, formatting numbers, safely summarizing DataFrames.

Number formatting and minimum-cell suppression come from airlock_core.cells, so every airlock formats and
suppresses the same way.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from airlock_core import cells, settings
from airlock_core.cells import sig
from airlock_core.guard import IdGuard, UserError, norm


@dataclass
class Context:
    guard: IdGuard
    min_cell: int = 5            # Frequencies below this are suppressed
    max_file_mb: float = 4000    # Maximum file size to load
    id_columns: frozenset = frozenset()  # Column names treated as ID columns (lowercase)
    # The [age] rule of the privacy rules: () -> (max, normalized column names). Statistics of these columns above
    # max are shown as "90+", values above max never. None: no age columns (only in tests of single handlers).
    age_rule: Callable[[], tuple[float, frozenset]] | None = None
    min_n: int = settings.STATS_MIN_N_FLOOR

    @property
    def numeric_minimum(self) -> int:
        return max(settings.STATS_MIN_N_FLOOR, self.min_n, self.min_cell)


def age_limit(col, ctx: Context) -> float | None:
    """The age limit when col is an age column under the privacy rules, else None."""
    if ctx.age_rule is None:
        return None
    age_max, cols = ctx.age_rule()
    return age_max if norm(col) in cols else None


def check_size(p: Path, ctx: Context) -> None:
    if p.stat().st_size > ctx.max_file_mb * 1024 ** 2:
        raise UserError(f"File is too large (limit {ctx.max_file_mb:.0f} MB; adjustable via MAX_FILE_MB).")


def fmt_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def small(n: int, ctx: Context) -> str:
    return cells.small(n, ctx.min_cell)


WITHHELD = "withheld (insufficient numeric support)"


def contributor_ids(ids: pd.Series) -> pd.Series:
    """Normalize locally for counting only. Missing or blank IDs cannot establish support."""
    return ids.reset_index(drop=True).astype("string").fillna("").map(norm).replace("", pd.NA)


def numeric_summary(s: pd.Series, ctx: Context, age_max: float | None = None, *,
                    contributors: tuple[pd.Series, ...] = ()) -> str:
    """Require finite values and distinct contributors on the same rows before computing any statistic."""
    s = pd.to_numeric(s, errors="coerce").reset_index(drop=True)
    valid = np.isfinite(s).fillna(False)
    s = s[valid]
    if s.empty:
        return "no numeric values"
    if len(s) < ctx.numeric_minimum:
        return WITHHELD
    for ids in contributors:
        used = ids[valid]
        if used.isna().any() or used.nunique() < ctx.numeric_minimum:
            return WITHHELD
    q = s.quantile([0.05, 0.25, 0.5, 0.75, 0.95])
    f = sig if age_max is None else (lambda x: cells.sig_age(x, age_max))
    return (f"mean={f(s.mean())} sd={sig(s.std())} "
            f"p5={f(q[0.05])} p25={f(q[0.25])} p50={f(q[0.5])} "
            f"p75={f(q[0.75])} p95={f(q[0.95])}")


def is_id_column(df: pd.DataFrame, col, ctx: Context) -> bool:
    if (str(col).lower() in ctx.id_columns or ctx.guard.contains_id(col)
            or norm(col) in {"individualid", "participantid", "personid", "subjectid", "sampleid", "iid"}):
        return True
    s = df[col].dropna()
    if s.empty or pd.api.types.is_float_dtype(s):
        return False
    return s.astype(str).head(2000).map(ctx.guard.is_id).mean() >= 0.5


def _pooled_summary(block: pd.DataFrame, ctx: Context) -> str:
    """A matrix of many features from one sample still has only one contributor."""
    if block.shape[1] < ctx.numeric_minimum:
        return WITHHELD
    # A substring match or a duplicate suffix cannot establish another sample.
    if not all(ctx.guard.is_id(c) for c in block.columns):
        return WITHHELD
    values = block.apply(pd.to_numeric, errors="coerce")
    contributing = np.isfinite(values).any(axis=0)
    if len({norm(c) for c in block.columns[contributing]}) < ctx.numeric_minimum:
        return WITHHELD
    return numeric_summary(values.stack(), ctx)


def describe_dataframe(df: pd.DataFrame, ctx: Context, title: str, max_cols: int = 200, *,
                       columns: list | None = None, withhold_numeric: bool = False) -> str:
    """Safely summarize a DataFrame. New tabular formats can reuse this.

    - Columns whose names are sample IDs (e.g. sample columns of an expression matrix) are pooled into one distribution
    - Values of ID columns are never shown
    - Top values of string columns are shown only if their frequency is >= min_cell and they contain no IDs
    - Age columns (privacy rules): statistics above the limit are shown as "90+"; values above it are not shown
    """
    g = ctx.guard
    selected = list(df.columns) if columns is None else columns
    # The columns option controls display only. Check IDs on the original, unprojected table.
    sample_set = {c for c in df.columns if g.contains_id(c)}
    sample_cols = [c for c in selected if c in sample_set]
    other_cols = [c for c in selected if c not in sample_set]
    id_cols = {c for c in df.columns if c not in sample_set and is_id_column(df, c, ctx)}
    keys = tuple(contributor_ids(df[c]) for c in id_cols)
    lines = [f"{title}: {len(df)} rows × {len(selected)} columns"]
    if sample_cols:
        block = df[sample_cols]
        summary = WITHHELD if withhold_numeric else _pooled_summary(block, ctx)
        lines.append(f"[{len(sample_cols)} sample columns (column names are sample IDs)] "
                     f"missing={sig(block.isna().mean().mean())} pooled distribution: {summary}")
    for c in other_cols[:max_cols]:
        s = df[c]
        name = g.mask(str(c))
        miss = sig(s.isna().mean())
        nuniq = s.nunique(dropna=True)
        age_max = age_limit(c, ctx)
        if c in id_cols:
            lines.append(f"- {name}: ID column (values hidden) unique={nuniq} missing={miss}")
        elif pd.api.types.is_numeric_dtype(s) and not pd.api.types.is_bool_dtype(s):
            summary = WITHHELD if withhold_numeric else numeric_summary(s, ctx, age_max, contributors=keys)
            lines.append(f"- {name}: numeric missing={miss} unique={nuniq} {summary}")
        else:
            if nuniq > max(50, 0.5 * len(s)):
                top = "(hidden: too many distinct values)"
            else:
                vc = s.dropna().astype(str).value_counts()
                shown = [f"{v}={n}" for v, n in vc.head(5).items()
                         if n >= ctx.min_cell and not g.contains_id(v)
                         and not (age_max is not None and cells.above_age(v, age_max))]
                top = "top: " + ", ".join(shown) if shown else "(no top values can be shown)"
            lines.append(f"- {name}: string missing={miss} unique={nuniq} {top}")
    if len(other_cols) > max_cols:
        lines.append(f"… and {len(other_cols) - max_cols} more columns")
    return "\n".join(lines)
