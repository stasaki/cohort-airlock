"""Value shapes for the shape_counts tool: how a file is written, without its values.

A shape replaces every run of letters with A and every run of digits with 9, and keeps the other characters:
12.5 -> 9.9, 3.1e-05 -> 9.9e-9, chr1 -> A9, <0.01 -> <9.9, S-ABC-XY123 -> A-A-A9, "Lewy body" -> A A.
Runs are collapsed, so lengths are not shown ("M" and "Female" are both A, 7 and 1234 are both 9). Missing-value
and boolean words (NA, NaN, NULL, None, Inf, TRUE, FALSE, ...) and empty strings are shown as they are.

Only counts of shapes are returned, and shapes found in fewer than ctx.min_cell rows (or lines) are merged into
one "(other)" row, as in value_counts. A shape contains no letters or digits from the data except the words
above and the e of a number in scientific notation, so it cannot contain a sample ID.
"""

from __future__ import annotations

import gzip
import re
from collections import Counter
from pathlib import Path

import pandas as pd

from common import Context, small
from airlock_core.guard import UserError

KEEP = {"NA", "N/A", "NaN", "nan", "NAN", "NULL", "null", "Null", "None", "none", "Inf", "-Inf", "inf", "-inf",
        "TRUE", "FALSE", "True", "False", "true", "false"}
NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
LETTERS = re.compile(r"[^\W\d_]+")
DIGITS = re.compile(r"\d+")
SPACES = re.compile(r" {2,}")
MAX_SHAPE = 60          # longer value shapes are cut (free text)
MAX_LINE_SHAPE = 400    # longer line shapes are cut
MAX_COLS = 200
MAX_POOLED_CELLS = 2_000_000
MAX_LINES = 2_000_000
SEP_ALIASES = {"tab": "\t", "\\t": "\t", "comma": ",", "space": " "}
SEP_BY_EXT = {".csv": ",", ".tsv": "\t", ".txt": "\t", ".bed": "\t", ".vcf": "\t", ".gtf": "\t", ".gff": "\t"}
MISSING = "(missing)"   # a cell the reader left empty (not the text "NA")
EMPTY = "(empty)"       # an empty string


def shape(v) -> str:
    s = str(v)
    if s == "":
        return EMPTY
    if s.strip() in KEEP:
        return s.strip()
    if NUMBER.fullmatch(s):
        out = DIGITS.sub("9", s).replace("E", "e")
    else:
        out = DIGITS.sub("9", LETTERS.sub("A", s))
    out = SPACES.sub(" ", out).replace("\t", "\\t").replace("\r", "\\r").replace("\n", "\\n")
    return out if len(out) <= MAX_SHAPE else out[:MAX_SHAPE] + "…"


def series_shapes(s: pd.Series) -> Counter:
    """Shape counts of one column; missing cells count as (missing). Shapes are computed once per distinct value."""
    c: Counter = Counter()
    miss = int(s.isna().sum())
    if miss:
        c[MISSING] += miss
    for v, n in s.dropna().astype(str).value_counts().items():
        c[shape(v)] += int(n)
    return c


def format_counts(c: Counter, ctx: Context, top: int, indent: str = "    ") -> list[str]:
    shown, rest_n, rest_k = [], 0, 0
    for sh, n in c.most_common():
        if n >= ctx.min_cell and len(shown) < top:
            shown.append(f"{indent}{sh}\t{n}")
        else:
            rest_n += n
            rest_k += 1
    if rest_k:
        shown.append(f"{indent}(other: {rest_k} shape{'s' if rest_k != 1 else ''})\t{small(rest_n, ctx)}")
    return shown


LEGEND = ("Shapes: letter runs -> A, digit runs -> 9, other characters kept (12.5 -> 9.9, 3e-05 -> 9e-9, chr1 -> A9); "
          "NA/NaN/NULL/TRUE/FALSE as is; (empty) = empty string, (missing) = no value. "
          "Shapes in fewer than {k} {unit} are merged into (other).")


def shape_columns(df: pd.DataFrame, ctx: Context, title: str, columns: str = "", top: int = 10) -> str:
    """Shape counts per column. Columns whose names are sample IDs are pooled; ID columns are marked, not hidden
    (their shape shows the ID format, never an ID)."""
    from common import is_id_column
    g = ctx.guard
    want = [w.strip().lower() for w in columns.split(",") if w.strip()]
    cols = [c for c in df.columns if any(w in str(c).lower() for w in want)] if want else list(df.columns)
    if want and not cols:
        raise UserError("No columns match (check column names with describe_file).")
    sample_cols = [c for c in cols if g.contains_id(c)]
    sample_set = set(sample_cols)
    other = [c for c in cols if c not in sample_set]
    picked = f" [{len(cols)} of {df.shape[1]} columns]" if want else ""
    lines = [f"{title}{picked}: {len(df)} rows × {df.shape[1]} columns",
             LEGEND.format(k=ctx.min_cell, unit="rows")]
    if sample_cols:
        per_col = max(1, len(df))
        k = max(1, min(len(sample_cols), MAX_POOLED_CELLS // per_col))
        pooled = df[sample_cols[:k]].stack(future_stack=True)
        note = f", shapes from the first {k}" if k < len(sample_cols) else ""
        c = series_shapes(pooled)
        lines.append(f"- [{len(sample_cols)} sample columns (names are sample IDs){note}]: "
                     f"{len(c)} shape{'s' if len(c) != 1 else ''}")
        lines += format_counts(c, ctx, top)
    for col in other[:MAX_COLS]:
        c = series_shapes(df[col])
        mark = " (ID column)" if is_id_column(df, col, ctx) else ""
        lines.append(f"- {g.mask(str(col))}{mark}: {len(c)} shape{'s' if len(c) != 1 else ''}")
        lines += format_counts(c, ctx, top)
    if len(other) > MAX_COLS:
        lines.append(f'… and {len(other) - MAX_COLS} more columns: pass columns="name1,name2" (parts of names work)')
    return "\n".join(lines)


def _rle(parts: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(parts):
        j = i
        while j + 1 < len(parts) and parts[j + 1] == parts[i]:
            j += 1
        out.append(parts[i] if j == i else f"{parts[i]} ×{j - i + 1}")
        i = j + 1
    return out


def line_shape(line: str, sep: str | None) -> str:
    end = ""
    if line.endswith("\r"):
        line, end = line[:-1], "  \\r"
    fields = line.split(sep) if sep else [line]
    out = " | ".join(_rle([shape(f) for f in fields])) + end
    return out if len(out) <= MAX_LINE_SHAPE else out[:MAX_LINE_SHAPE] + "…"


def _sep_name(sep: str | None) -> str:
    if not sep:
        return "nothing (whole lines)"
    return {"\t": "tabs", ",": "commas", " ": "spaces"}.get(sep, f"'{sep}'")


def shape_lines(p: Path, ctx: Context, opts: dict, top: int = 20) -> str:
    """Shape counts of whole lines of a plain or gzipped text file, fields split at the delimiter."""
    with open(p, "rb") as f:
        head = f.read(8192)
    gz = head[:2] == b"\x1f\x8b"
    if gz:
        try:
            with gzip.open(p, "rb") as f:
                head = f.read(8192)
        except (OSError, EOFError):
            raise UserError("Could not decompress this file (not valid gzip).") from None
    if b"\x00" in head:
        raise UserError('This is a binary file; mode="lines" reads plain or gzipped text only.')
    try:
        max_lines = max(1, min(int(opts.get("max_lines", 200_000)), MAX_LINES))
    except ValueError:
        raise UserError("max_lines must be a number.") from None
    sep = opts.get("sep")
    if sep:
        sep = SEP_ALIASES.get(sep, sep)
    else:
        from formats import base_suffix
        sep = SEP_BY_EXT.get(base_suffix(p))
    opener = gzip.open if gz else open
    c: Counter = Counter()
    n = 0
    more = False
    with opener(p, "rt", encoding="utf-8", errors="replace", newline="") as f:
        for line in f:
            if n >= max_lines:
                more = True
                break
            line = line[:-1] if line.endswith("\n") else line
            if sep is None and n == 0:
                sep = "\t" if "\t" in line else "," if "," in line else None
            c[line_shape(line, sep)] += 1
            n += 1
    name = ctx.guard.mask(p.name)
    lines = [f"{name}: {'first ' if more else ''}{n} lines, fields split at {_sep_name(sep)} "
             f"(' | ' between fields, ×N = N identical fields in a row, \\r = Windows line ending)",
             LEGEND.format(k=ctx.min_cell, unit="lines"),
             f"{len(c)} line shapes"]
    lines += format_counts(c, ctx, top, indent="  ")
    return "\n".join(lines)
