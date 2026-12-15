"""Sample ID detection and masking, column privacy rules, path restriction, safe errors.

Only the standard library is used, so host scripts and runner containers can import this file as-is.
"""

from __future__ import annotations

import csv
import io
import json
import re
import tomllib
from pathlib import Path


class UserError(Exception):
    """Exception whose message is safe to show to Claude as-is.

    Raise this inside a handler to explain why something cannot be summarized.
    Other exceptions (e.g. from pandas) may contain real data values in their messages,
    so the server replaces them with just the exception type name.
    """


def norm(s) -> str:
    """Normalization that ignores differences in case and separators."""
    return re.sub(r"[^0-9a-z]", "", str(s).lower())


_TOKEN_SPLIT = re.compile(r"[\s,;\"'|/\\()\[\]{}:=]+")


class IdGuard:
    """Load the sample ID list, and detect and mask IDs in strings.

    - Exact matches are checked against all IDs.
    - Partial matches (e.g. the ID inside the file name "GTX-0001_rna.bam") are checked
      only for IDs whose normalized length is >= min_len (to avoid false positives on short numeric IDs).
    - A numeric ID with leading zeros ("00012345") also matches without them ("12345"), because files that
      store it as a number drop the zeros. That form matches only as a whole value, like a short ID: as a
      substring it would also hit ordinary decimals such as 0.1123455.

    IDs are found by looking up substrings of each ID length in a set, not with one regex of all IDs:
    with tens of thousands of IDs the regex took seconds per 100 KB of text or per 1,000 file names.
    """

    def __init__(self, path: Path, min_len: int = 4):
        self.path = path
        self.min_len = min_len
        self._mtime = None
        self._ids: set[str] = set()
        self._long: set[str] = set()       # normalized IDs of min_len or more
        self._lengths: list[int] = []      # their distinct lengths
        self._raw_long: set[str] = set()   # long IDs as written (lowercase), for mask()
        self._raw_lengths: list[int] = []  # their distinct lengths, longest first

    def ensure(self) -> None:
        if not self.path.is_file():
            raise UserError(
                "Sample ID list not found. "
                "For safety, all tools are disabled until the list is provided.")
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        raw = [l.strip() for l in self.path.read_text().splitlines()]
        raw = [r for r in raw if r and not r.startswith("#")]
        if not raw:
            raise UserError("The sample ID list is empty.")
        self._ids = {norm(r) for r in raw if norm(r)}
        self._ids |= {r.lstrip("0") for r in raw if r.isdigit() and r.startswith("0") and r.strip("0")}
        long_raw = sorted({r for r in raw if len(norm(r)) >= self.min_len}, key=len, reverse=True)
        self._long = {norm(r) for r in long_raw}
        self._lengths = sorted({len(n) for n in self._long})
        self._raw_long = {r.lower() for r in long_raw}
        self._raw_lengths = sorted({len(r) for r in self._raw_long}, reverse=True)
        self._mtime = mtime

    @property
    def n_ids(self) -> int:
        return len(self._ids)

    def is_id(self, s) -> bool:
        return norm(s) in self._ids

    def _has_long_id(self, n: str) -> bool:
        """Whether the normalized string n contains a long ID anywhere."""
        return any(n[k:k + L] in self._long for L in self._lengths for k in range(len(n) - L + 1))

    def contains_id(self, s) -> bool:
        n = norm(s)
        return n in self._ids or self._has_long_id(n)

    def mask(self, s: str) -> str:
        """Replace IDs in a string with <ID>. If they cannot all be replaced, mask the whole string."""
        s = str(s)
        if not self.contains_id(s):
            return s
        out = self._replace_raw(s)
        if self.contains_id(out.replace("<ID>", "")):
            return "<ID>" + "".join(Path(s).suffixes)
        return out

    def _replace_raw(self, s: str) -> str:
        """Replace long IDs written as in the list (ignoring case) with <ID>, scanning left to right and
        taking the longest ID at each position."""
        out, i, low = [], 0, s.lower()
        while i < len(s):
            L = next((L for L in self._raw_lengths if low[i:i + L] in self._raw_long), 0)
            out.append("<ID>" if L else s[i])
            i += L or 1
        return "".join(out)

    def text_has_id(self, text: str, strict: bool = True) -> bool:
        """Whether the text contains anything that looks like an ID.

        strict=True : also checks exact matches of short IDs (used to check summary file contents)
        strict=False: checks only partial matches of long IDs (used for the final check on tool output;
                      avoids false positives when statistics happen to equal short numeric IDs)
        """
        for tok in set(_TOKEN_SPLIT.split(text)):
            if not tok or tok == "<ID>":
                continue
            n = norm(tok)
            if strict and n in self._ids:
                return True
            if self._has_long_id(n):
                return True
        return False


_YEAR_ONLY = re.compile(r"\d{4}")
_MISSING = {"", "na", "nan", "none", "null"}
_MD_SEPARATOR = re.compile(r":?-+:?")


class PrivacyRules:
    """Column rules for files that leave the real-data side (read_summary and the export).

    Rules are read from TOML files on every check, so edits apply without a restart: a base file
    (airlock_core/privacy_rules.toml, generic HIPAA Safe Harbor rules) and optionally profile files on top
    (e.g. config/profiles/radc-rosmap/privacy_rules.toml, a cohort's own variable names). Lists
    (columns, person, stats) are combined; a single value (max, min_rows, ...) in a later file replaces
    the earlier one. Every file must exist, or nothing is returned.
    Column names are matched with norm(), so "Age_Death" == "age_death".

    - [age]       columns: numeric values above `max` are refused (group them as e.g. "90+")
    - [year_only] columns: only a 4-digit year or a missing value is allowed
    - [forbidden] columns: the column must not appear at all
    - [row_level] tables that look like one row per person are refused: at least `min_rows` rows,
                  at least `min_person_columns` columns about a person (the [age] and [year_only]
                  columns, or a part of the name in `person`) and no column with a part in `stats`
                  (n, mean, beta, p, ...). Without this section the check is off.

    A violating file is refused rather than rewritten, so it is clear which step must change.
    Error messages name the column but never include the offending value.
    """

    def __init__(self, path: Path | str | list):
        self.paths = [Path(p) for p in path] if isinstance(path, (list, tuple)) else [Path(path)]
        self.path = self.paths[0]

    def _load(self) -> tuple[float, set[str], set[str], set[str], dict]:
        cfg: dict = {}
        for path in self.paths:
            if not path.is_file():
                raise UserError("Privacy rules file not found. Summary files cannot be checked, so none are returned.")
            _merge_rules(cfg, tomllib.loads(path.read_text()))
        age = cfg.get("age", {})
        cols = lambda section: {norm(c) for c in cfg.get(section, {}).get("columns", [])}
        return float(age.get("max", 89)), cols("age"), cols("year_only"), cols("forbidden"), cfg.get("row_level", {})

    def age_columns(self) -> tuple[float, frozenset[str]]:
        """The [age] rule: (max, column names normalized with norm()). Statistics shown for these columns are
        top-coded with airlock_core.cells.sig_age / age_value."""
        age_max, age_cols, *_ = self._load()
        return age_max, frozenset(age_cols)

    def check_text(self, text: str, suffix: str) -> None:
        """Raise UserError if the file content breaks a rule. suffix is the file extension, e.g. ".tsv"."""
        age_max, age_cols, year_cols, forbidden, row_level = self._load()
        shape = _RowLevel(row_level, age_cols | year_cols) if row_level else None

        def check(col, values) -> None:
            c = norm(col)
            if c in forbidden:
                raise UserError(f"Column {col!r} must not be output. Remove it in the script that writes this file.")
            for v in values:
                if v is None or isinstance(v, bool):
                    continue
                s = str(v).strip()
                if s.lower() in _MISSING:
                    continue
                if c in age_cols:
                    try:
                        too_old = float(s) > age_max
                    except ValueError:
                        too_old = False  # already grouped, e.g. "90+"
                    if too_old:
                        raise UserError(
                            f"Column {col!r} has ages above {age_max:g}. Group them as "
                            f"\"{age_max + 1:g}+\" in the script that writes this file.")
                elif c in year_cols and not _YEAR_ONLY.fullmatch(s):
                    raise UserError(
                        f"Column {col!r} must contain only years (YYYY). "
                        "Reduce dates to the year in the script that writes this file.")

        if suffix == ".json":
            try:
                data = json.loads(text)
            except ValueError:
                raise UserError("Could not parse the JSON file, so it cannot be checked.") from None
            for col, values in _json_columns(data):
                check(col, values)
            tables = list(_json_tables(data))
        elif suffix == ".md":
            tables = []
            for header, rows in _md_tables(text):
                for i, col in enumerate(header):
                    check(col, [r[i] for r in rows if i < len(r)])
                tables.append((header, len(rows)))
        else:
            header, rows = _delimited_table(text, suffix)
            for i, col in enumerate(header):
                check(col, [r[i] for r in rows if i < len(r)])
            tables = [(header, len(rows))]
        if shape:
            for header, n_rows in tables:
                shape.check(header, n_rows)


def _merge_rules(into: dict, add: dict) -> None:
    """Add one rules file to another: lists are combined (in order, without repeats), other values replaced."""
    for k, v in add.items():
        if isinstance(v, dict) and isinstance(into.get(k), dict):
            _merge_rules(into[k], v)
        elif isinstance(v, list) and isinstance(into.get(k), list):
            into[k] = list(dict.fromkeys([*into[k], *v]))
        else:
            into[k] = v


def _name_parts(col) -> list[str]:
    """Split a column name into lowercase parts: "AgeAtDeath" and "age_at_death" -> ["age", "at", "death"]."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(col))
    return [p for p in re.split(r"[^0-9A-Za-z]+", s.lower()) if p]


class _RowLevel:
    """The [row_level] rule: refuse tables that look like one row per person (see PrivacyRules)."""

    def __init__(self, cfg: dict, exact_person: set[str]):
        self.min_rows = int(cfg.get("min_rows", 10))
        self.min_person = int(cfg.get("min_person_columns", 2))
        self.person = [str(w).lower() for w in cfg.get("person", [])]
        self.stats = {str(w).lower() for w in cfg.get("stats", [])}
        self.exact_person = exact_person

    def is_person(self, col) -> bool:
        if norm(col) in self.exact_person:
            return True
        # short words only as a whole part (sex, dx); 4+ letters also inside a part (apoe4, educ_years)
        return any(p == w or (len(w) >= 4 and w in p) for p in _name_parts(col) for w in self.person)

    def is_stat(self, col) -> bool:
        return any(p in self.stats for p in _name_parts(col))

    def check(self, header: list, n_rows: int) -> None:
        if n_rows < self.min_rows or any(self.is_stat(c) for c in header):
            return
        person = [str(c) for c in header if self.is_person(c)]
        if len(person) >= self.min_person:
            raise UserError(
                f"This table looks like one row per person ({n_rows} rows with columns {', '.join(person[:5])} "
                "and no statistic columns such as n, mean or beta). Summaries hold aggregates only: write "
                "per-person tables to processed/. If it is an aggregate, name its statistic columns "
                "(e.g. n, mean_tangles) in the script that writes it.")


def _json_tables(data):
    """Yield (columns, number of rows) for table-like JSON: lists of objects, pandas orients, dicts of columns."""
    if isinstance(data, list):
        if data and all(isinstance(x, dict) for x in data):
            yield list(dict.fromkeys(k for x in data for k in x)), len(data)
        for item in data:
            yield from _json_tables(item)
    elif isinstance(data, dict):
        if isinstance(data.get("columns"), list) and isinstance(data.get("data"), list):
            yield data["columns"], len(data["data"])
        values = list(data.values())
        if len(values) >= 2 and all(isinstance(v, list) for v in values) and len({len(v) for v in values}) == 1:
            yield list(data), len(values[0])  # {"age": [...], "sex": [...]}
        if values and all(isinstance(v, dict) for v in values):
            yield list(dict.fromkeys(k for v in values for k in v)), len(values)  # pandas orient="index"
            yield list(data), max(len(v) for v in values)  # pandas orient="columns"
        for v in values:
            yield from _json_tables(v)


def _delimited_table(text: str, suffix: str) -> tuple[list[str], list[list[str]]]:
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return [], []
    if suffix == ".tsv" or (suffix != ".csv" and "\t" in lines[0]):
        rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter="\t"))
    elif suffix == ".csv" or "," in lines[0]:
        rows = list(csv.reader(io.StringIO("\n".join(lines))))
    else:
        rows = [l.split() for l in lines]
    return rows[0], rows[1:]


def _md_tables(text: str):
    """Yield (header, rows) for each pipe table in a Markdown file."""
    block: list[list[str]] = []
    for line in [*text.splitlines(), ""]:
        if line.strip().startswith("|"):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if not all(_MD_SEPARATOR.fullmatch(c) for c in cells):
                block.append(cells)
        elif block:
            yield block[0], block[1:]
            block = []


def _json_columns(data):
    """Yield (key, values) for every key in every object, plus pandas "split" tables."""
    if isinstance(data, dict):
        if isinstance(data.get("columns"), list) and isinstance(data.get("data"), list):
            for i, col in enumerate(data["columns"]):
                yield col, [r[i] for r in data["data"] if isinstance(r, list) and i < len(r)]
        for k, v in data.items():
            yield k, v if isinstance(v, list) else [v]
            yield from _json_columns(v)
    elif isinstance(data, list):
        for item in data:
            yield from _json_columns(item)


def safe_path(rel: str, base: Path) -> Path:
    """Allow only paths inside base (prevents escaping via ../ or symlinks)."""
    base = base.resolve()
    p = (base / str(rel).lstrip("/")).resolve()
    if p != base and base not in p.parents:
        raise UserError("Cannot access paths outside the allowed directory.")
    if not p.exists():
        raise UserError(f"Not found: {rel}")
    return p
