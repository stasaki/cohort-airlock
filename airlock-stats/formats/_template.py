"""Template for adding a new format.

Usage: copy this file, give it a name that does not start with "_" (e.g. vcf.py),
and rewrite match and describe. It is loaded automatically when the server restarts.

Rules
- Return only aggregate values. Never return rows (individual-level records) as-is.
- For sample names/IDs, return counts only. If a name must be shown, pass it through ctx.guard.mask().
- When returning frequencies, suppress those below ctx.min_cell with common.small().
- Use common.numeric_summary(series, ctx, contributors=...) for distributions. Never return min/max.
- Raise UserError for errors whose reason should be shown to Claude.
- Do not load large files whole; count them by streaming.
"""

from __future__ import annotations

from pathlib import Path

from common import Context, check_size, sig, small
from formats import Format, base_suffix, register
from airlock_core.guard import UserError


def match(p: Path) -> bool:
    return base_suffix(p) == ".example"


def describe(p: Path, ctx: Context, opts: dict) -> str:
    check_size(p, ctx)
    n_lines = 0
    with open(p) as f:
        for _ in f:
            n_lines += 1
    return f"{ctx.guard.mask(p.name)}: {n_lines} lines"


register(Format(
    name="example",
    description="Template (not actually used)",
    match=match,
    describe=describe,
    load_table=None,   # Pass a function if the file can be read as a table; this enables value_counts
    options={},
))
