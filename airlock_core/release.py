"""The last step before text leaves the real-data side: safe errors, the final ID check, the audit log.

run_checked() wraps the function that builds a tool's answer:
1. The sample ID list must be readable, or nothing is returned.
2. A UserError's message is returned as is (it is written to be safe). Any other exception may carry real
   values in its message, so only its type name is returned; the full message goes to the audit log.
3. The answer is withheld if anything in it looks like a sample ID (long IDs, also inside other strings).
   Short IDs are not checked here, because statistics can equal short numeric IDs by chance; handlers
   mask them, and file contents are checked with the strict check (IdGuard.text_has_id(strict=True)).
4. Long answers are truncated, and every call is logged with its status (ok, error, blocked).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from airlock_core.audit import AuditLog
from airlock_core.guard import IdGuard, UserError

WITHHELD = "Error: output withheld because it contained a string that looks like a sample ID (logged)."


def run_checked(tool: str, args: dict, fn: Callable[[], str], *, guard: IdGuard, audit: AuditLog,
                max_chars: int = 50000, extra: dict | None = None) -> str:
    """extra: more fields for the audit record (e.g. caller, spec_id); fn may fill it while it runs."""
    try:
        guard.ensure()
        out = fn()
    except UserError as e:
        out = f"Error: {e}"
        audit.write(tool, args, out, "error", extra)
        return out
    except Exception as e:  # Unexpected exceptions may carry real data in their messages, so return only the type name
        out = f"Error ({type(e).__name__}): could not process the request. See the server log for details."
        audit.write(tool, args, f"{out} / {e!r}", "error", extra)
        return out
    # Second line of defense: withhold any tool's output if it contains anything that looks like an ID
    if guard.text_has_id(out, strict=False):
        audit.write(tool, args, out, "blocked", extra)
        return WITHHELD
    if len(out) > max_chars:
        out = out[:max_chars] + "\n…(truncated: output too long)"
    audit.write(tool, args, out, "ok", extra)
    return out


# ---------------------------------------------------------------- analysis results (airlock-questions)
REASON_ID = "ID-like content"
REASON_N = "n below minimum"
REASON_CELL = "cell below minimum"
REASON_COLUMN = "unexpected column"
HIT_KINDS = ("n_exact", "n_token", "n_substring", "n_name", "n_numeric_token", "n_digit_run")
_ROW_TOKEN = re.compile(r"[\s\W_]+")             # tokens for the ID check: split at spaces and punctuation,
_WORD_TOKEN = re.compile(r"[\s,;|()=:<>\[\]{}\"']+")  # and split only at spaces and separators ("GTX-0001")
_TEXT_TOKEN = re.compile(r"[\s()|;,:=+<>]+")     # tokens for the numeric-token check (as the engine splits)


@dataclass(frozen=True)
class Verdict:
    """The release decision for one result. reason is one category (REASON_*), safe to show; hits are counts
    per check (HIT_KINDS), for the audit log only, never for the caller."""
    passed: bool
    reason: str | None
    hits: dict = field(default_factory=dict)


def _cells(counts: dict | None, key: str) -> list[int]:
    v = (counts or {}).get(key)
    if v is None:
        return []
    if isinstance(v, dict):
        v = list(v.values())
    if not isinstance(v, (list, tuple)):
        v = [v]
    return [int(x) for x in v if x is not None]


def check_rows(rows: list[dict], counts: dict | None, *, columns, guard: IdGuard, rules: dict,
               exempt=frozenset(), key_names=(), extra_hits: dict | None = None) -> Verdict:
    """Whether analysis rows (one result) may be released.

    rows: the rows as they will be released (numbers already formatted with cells.format_number, texts with
    cells.sanitize_text); counts: the internal counts of the result (n, x_levels, s_levels, xs_cells, events,
    ordinal_levels), never released; columns: the allowed column names; exempt: columns not checked for digit
    runs (hashes); key_names: names of ID columns (e.g. the registry's key and ID_COLUMNS) that must not appear in
    a cell; extra_hits: hit counts from another scan (the engine's own scan against its source keys).

    Checks: every cell against the ID list (exact value, any token, long IDs inside a value), ID column names in
    a cell, whole numbers inside text cells, runs of rules["digit_run"] digits outside exempt columns, the count
    thresholds (rules["min_n_model"], ["min_cell"], ["min_ordinal_level"]) and the column allowlist. One reason
    is returned; when several apply, the last of: ID-like content, n below minimum, cell below minimum,
    unexpected column."""
    guard.ensure()
    hits = dict.fromkeys(HIT_KINDS, 0)
    digit_run = re.compile(r"[0-9]{%d,}" % int(rules["digit_run"]))
    keys = [k.lower() for k in key_names if k]
    for row in rows:
        for col, v in row.items():
            if v is None:
                continue
            s = str(v)
            if guard.is_id(s):
                hits["n_exact"] += 1
            if any(t and guard.is_id(t) for t in [*_ROW_TOKEN.split(s), *_WORD_TOKEN.split(s)]):
                hits["n_token"] += 1
            if guard.contains_id(s):
                hits["n_substring"] += 1
            if any(k in s.lower() for k in keys):
                hits["n_name"] += 1
            if isinstance(v, str) and not _looks_numeric(s) and any(t.isdigit() for t in _TEXT_TOKEN.split(s)):
                hits["n_numeric_token"] += 1
            if col not in exempt and digit_run.search(s):
                hits["n_digit_run"] += 1
    for k, n in (extra_hits or {}).items():
        hits[k] = hits.get(k, 0) + int(n)
    reason = None
    if any(hits.values()):
        reason = REASON_ID
    n = (counts or {}).get("n")
    if n is not None:
        if int(n) < rules["min_n_model"]:
            reason = REASON_N
        cells = [c for key in ("x_levels", "s_levels", "xs_cells", "events") for c in _cells(counts, key)]
        if any(c < rules["min_cell"] for c in cells) or \
                any(c < rules["min_ordinal_level"] for c in _cells(counts, "ordinal_levels")):
            reason = REASON_CELL
    allowed = set(columns)
    if any(col not in allowed for row in rows for col in row):
        reason = REASON_COLUMN
    return Verdict(reason is None, reason, hits)


def _looks_numeric(s: str) -> bool:
    """A cell that is one formatted number ("1.23450e-02", "400", "-Inf") rather than text with numbers in it."""
    try:
        float(s)
        return True
    except ValueError:
        return False


def withheld_rows(rows: list[dict], reason: str, value_columns, *, status_column: str = "status",
                  detail_column: str = "status_detail", status: str = "withheld") -> list[dict]:
    """Rows that were not released: every value column empty, the status set, the reason category as the
    detail. Nothing that triggered the decision is kept."""
    blank = set(value_columns)
    return [{**{c: (None if c in blank else v) for c, v in row.items()},
             status_column: status, detail_column: reason} for row in rows]
