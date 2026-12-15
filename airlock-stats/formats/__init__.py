"""Registry of handlers, one per file format.

To add a new format, just put one .py file in this folder and call register()
(starting from a copy of _template.py is recommended). Files whose names start with "_" are not loaded.

Each handler returns a summary string. It never returns individual-level records.
The server runs a final ID-leak check on all output, but that is only the second line of defense,
so handlers must still report only counts for sample names/ID columns and suppress frequencies below ctx.min_cell.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import pandas as pd

from common import Context
from airlock_core.guard import UserError

COMPRESSION_SUFFIXES = {".gz", ".bgz", ".bz2", ".zst", ".xz"}


@dataclass
class Format:
    name: str                       # Format name (also used when specifying it explicitly via the "format" option)
    description: str                # Description shown to Claude by list_formats
    match: Callable[[Path], bool]   # Whether this handler can handle the file (judged by extension or leading bytes)
    describe: Callable[[Path, Context, dict], str]   # Returns the summary
    load_table: Callable[[Path, Context, dict], pd.DataFrame] | None = None  # Set if the file can be read as a table (for value_counts)
    options: dict[str, str] = field(default_factory=dict)  # Accepted options and their descriptions
    priority: int = 0               # When several formats match, the higher priority wins
    aliases: tuple[str, ...] = ()   # Accepted for explicit requests only, never listed or auto-detected


REGISTRY: list[Format] = []


def register(fmt: Format) -> Format:
    REGISTRY.append(fmt)
    REGISTRY.sort(key=lambda f: -f.priority)
    return fmt


def base_suffix(p: Path) -> str:
    """Last extension, ignoring compression suffixes (e.g. expr.bed.gz -> .bed)."""
    sufs = [s.lower() for s in p.suffixes]
    while sufs and sufs[-1] in COMPRESSION_SUFFIXES:
        sufs.pop()
    return sufs[-1] if sufs else ""


COLUMNS_OPTION = ('Only these columns: comma-separated names or parts of names, case-insensitive '
                  '(e.g. "tang,nft"). Summaries show at most 200 columns, so use this for wide tables.')
MAX_SHOWN_COLUMNS = 200  # common.describe_dataframe's default max_cols


def describe_table(df: pd.DataFrame, ctx: Context, title: str, opts: dict, *,
                   withhold_numeric: bool = False) -> str:
    """common.describe_dataframe with the "columns" option and a hint when columns are cut off."""
    from common import describe_dataframe
    want = [w.strip().lower() for w in str(opts.get("columns") or "").split(",") if w.strip()]
    if want:
        keep = [c for c in df.columns if any(w in str(c).lower() for w in want)]
        if not keep:
            raise UserError("No columns match the columns option (check column names with describe_file).")
        title = f"{title} [{len(keep)} of {df.shape[1]} columns]"
    out = describe_dataframe(df, ctx, title, columns=keep if want else None, withhold_numeric=withhold_numeric)
    if (len(keep) if want else df.shape[1]) > MAX_SHOWN_COLUMNS:
        out += '\nTo see other columns, pass columns="name1,name2" (parts of names work).'
    return out


def detect(p: Path) -> Format | None:
    for fmt in REGISTRY:
        try:
            if fmt.match(p):
                return fmt
        except OSError:
            continue
    return None


def get(name: str) -> Format | None:
    return next((f for f in REGISTRY if f.name == name or name in f.aliases), None)


# Automatically load the handlers in this folder
for _m in pkgutil.iter_modules(__path__):
    if not _m.name.startswith("_"):
        importlib.import_module(f"{__name__}.{_m.name}")
