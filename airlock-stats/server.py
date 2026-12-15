"""airlock-stats: an MCP server that returns only aggregate values from real data (/data).

Layout
- airlock_core/ (repository root): sample ID detection and masking, privacy rules, path restriction, the final
               check and the audit log applied to all output (shared by every airlock)
- common.py  : safe DataFrame summaries (tools for handlers)
- formats/   : one handler per file format. To add a format, put one file here
- server.py  : MCP tool definitions

Two layers of defense
1. Each handler builds a summary with IDs masked
2. The server inspects every tool's output at the end and withholds it if anything looks like an ID
"""

from __future__ import annotations

import fnmatch
import gzip
import os
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import pandas as pd
from mcp.server.mcpserver import Context as MCPContext, MCPServer
from mcp.server.transport_security import TransportSecuritySettings

import fileinfo
import formats
import shapes
from common import Context, age_limit, fmt_size, is_id_column, small
from airlock_core.cells import above_age
from airlock_core import ProjectTokens, settings
from airlock_core.audit import AuditLog
from airlock_core.guard import IdGuard, PrivacyRules, UserError, safe_path
from airlock_core.release import run_checked

# ---------------------------------------------------------------- Settings
DATA_ROOT = settings.data_root().resolve()
LOG_DIR = Path(os.environ.get("LOG_DIR", "/logs"))
SAMPLE_ID_FILE = settings.sample_id_file()
MAX_RETURN_CHARS = int(os.environ.get("MAX_RETURN_CHARS", "50000"))
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "ALLOWED_HOSTS", "airlock-stats:8000,localhost:8000,127.0.0.1:8000").split(",") if h.strip()]
SUMMARY_EXT = {".tsv", ".csv", ".txt", ".md", ".json"}
DOCS_FILE = os.environ.get("DOCS_FILE")  # default: DATA_ROOT/meta/docs.txt
DOC_EXT = {".tsv", ".csv", ".txt", ".md"}
MAX_DOC_MB = float(os.environ.get("MAX_DOC_MB", "5"))
MAX_SUMMARY_MB = float(os.environ.get("MAX_SUMMARY_MB", "50"))
MAX_CHECKSUM_GB = float(os.environ.get("MAX_CHECKSUM_GB", "50"))
try:
    RULES = PrivacyRules(settings.privacy_rules_files())
    stats_min_n = settings.stats_min_n()
except settings.SettingError as e:  # also stops export.py and anything else that imports the server
    raise SystemExit(f"Refusing to start: {e}") from None
if _missing := [str(p) for p in RULES.paths if not Path(p).is_file()]:  # e.g. a typo in PRIVACY_PROFILE
    raise SystemExit(f"Refusing to start: privacy rules file not found: {', '.join(_missing)}. "
                     "Check PRIVACY_PROFILE (container paths, e.g. /app/profiles/...) and PRIVACY_RULES_FILE.")

CTX = Context(
    guard=IdGuard(SAMPLE_ID_FILE, min_len=settings.min_id_len()),
    min_cell=settings.min_cell(),
    min_n=stats_min_n,
    max_file_mb=float(os.environ.get("MAX_FILE_MB", "4000")),
    id_columns=settings.id_columns(),
    age_rule=lambda: RULES.age_columns(),  # follows RULES, which is re-read from its files on every call
)

mcp = MCPServer(
    "stats",
    instructions=(
        "This server returns only aggregate values from real data. It never returns individual-level records or sample IDs. "
        "Use list_files to see files, their formats and modification times, describe_file for summaries, "
        "file_info for a file's exact size, times and symlink target (same_as=other path: identical contents?), "
        "value_counts for category frequencies, and shape_counts to see how values are written (number formats, "
        "missing-value codes, mixed types, delimiters) without the values. list_formats shows the supported formats. "
        "Files in summary/ written by the analysis pipeline can be read with read_summary. "
        "To find which variables or datasets exist (e.g. phenotype catalogs, dataset READMEs), call read_doc() first, "
        "then read_doc(path) or read_doc(folder, search=word)."
    ),
)


# ---------------------------------------------------------------- Shared execution, checks, logging
STATS_TOKENS = ProjectTokens("/stats-access/tokens")


def _run(tool: str, args: dict, fn, ctx=None) -> str:
    """Every tool goes through airlock_core.release.run_checked: safe errors, the final ID check, the audit log."""
    # Direct Python calls (export and tests) have no HTTP context. The listening
    # server always requires a token, even if context injection fails.
    extra = {}
    if ctx is not None or __name__ == "__main__":
        headers = getattr(ctx, "headers", None) or {}
        project = STATS_TOKENS.project(headers.get("authorization"))
        if project is None:
            out = "Error: interactive project token required."
            AuditLog(LOG_DIR).write(tool, args, out, "blocked")
            return out
        extra["caller"] = project
    return run_checked(tool, args, fn, guard=CTX.guard, audit=AuditLog(LOG_DIR), max_chars=MAX_RETURN_CHARS,
                       extra=extra)


def _resolve_format(p: Path, opts: dict) -> formats.Format:
    name = opts.get("format")
    fmt = formats.get(name) if name else formats.detect(p)
    if fmt is None:
        raise UserError(f"Unsupported format ({p.name if not CTX.guard.contains_id(p.name) else '<ID>'}). "
                        "Check supported formats with list_formats, or specify one with the format option."
                        if not name else f"No format named {name}. Check list_formats.")
    return fmt


# ---------------------------------------------------------------- Documentation allowlist (meta/docs.txt)
def _doc_patterns() -> list[tuple[str, str]]:
    """(pattern, label) per line of the docs allowlist. Re-read on every call, so edits apply without a restart.

    Line format: <pattern relative to DATA_ROOT>  <label>. # starts a comment. A pattern is matched part by part
    (each / separated part with fnmatch, case-sensitive), so * never crosses a folder.
    """
    f = Path(DOCS_FILE) if DOCS_FILE else DATA_ROOT / "meta" / "docs.txt"
    if not f.is_file():
        return []
    out = []
    for line in f.read_text(errors="replace").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        pat, _, label = line.partition(" ")
        parts = pat.strip("/").split("/")
        if pat.startswith("/") or ".." in parts or "**" in parts:
            continue  # absolute, escaping or recursive patterns are ignored
        out.append(("/".join(parts), label.strip()))
    return out


def _matches(rel: str, pattern: str) -> bool:
    a, b = rel.split("/"), pattern.split("/")
    return len(a) == len(b) and all(fnmatch.fnmatchcase(x, y) for x, y in zip(a, b))


def _is_doc(rel: str, patterns) -> bool:
    return any(_matches(rel, pat) for pat, _ in patterns)


def _rel(p: Path) -> str:
    return p.relative_to(DATA_ROOT).as_posix()


def _doc_files(patterns, under: Path | None = None) -> list[Path]:
    """Allowlisted files (optionally only those under a folder), sorted, resolved inside DATA_ROOT."""
    found = set()
    for pat, _ in patterns:
        for p in DATA_ROOT.glob(pat):
            r = p.resolve()
            if (p.is_file() and (r == DATA_ROOT or DATA_ROOT in r.parents)
                    and (under is None or under == p.parent or under in p.parents)):
                found.add(p)
    return sorted(found)


def _read_text(p: Path, allowed: set[str], max_mb: float, setting: str) -> tuple[str, str]:
    """(text, extension) of a plain or gzipped text file; x.csv.gz gives the text and ".csv".

    The size limit applies to the decompressed text, so a small archive cannot expand without bound.
    """
    gz = p.suffix.lower() == ".gz"
    ext = Path(p.stem).suffix.lower() if gz else p.suffix.lower()
    if ext not in allowed:
        raise UserError(f"Supported formats: {', '.join(sorted(allowed))} (optionally gzipped, e.g. .csv.gz)")
    limit = int(max_mb * 1024 ** 2)
    too_big = UserError(f"File is too large (limit {max_mb:g} MB uncompressed; adjustable via {setting}).")
    if gz:
        try:
            with gzip.open(p, "rb") as f:
                data = f.read(limit + 1)
        except (OSError, EOFError):
            raise UserError("Could not decompress this file (not valid gzip).") from None
    else:
        if p.stat().st_size > limit:
            raise too_big
        data = p.read_bytes()
    if len(data) > limit:
        raise too_big
    return data.decode("utf-8", errors="replace"), ext


def _doc_text(p: Path) -> str:
    """The text of one allowlisted doc, after the same checks as read_summary."""
    text, ext = _read_text(p, DOC_EXT, MAX_DOC_MB, "MAX_DOC_MB")
    if CTX.guard.text_has_id(text, strict=True):
        raise UserError("Cannot return this doc because it contains strings that look like sample IDs.")
    RULES.check_text(text, ext)
    return text


def _docs_by_dir(patterns) -> dict[Path, list[Path]]:
    by_dir: dict[Path, list[Path]] = defaultdict(list)
    for d in _doc_files(patterns):
        by_dir[d.parent].append(d)
    return by_dir


def _docs_next_to(p: Path, by_dir: dict[Path, list[Path]]) -> list[Path]:
    """Allowlisted docs in the same folder whose names start with this file's stem (x.rds -> x_catalog.csv)."""
    stem = p.name.split(".", 1)[0]
    return [d for d in by_dir.get(p.parent, [])
            if d != p and d.name.startswith(stem) and d.name[len(stem):][:1] in ("_", ".", "-")]


# ---------------------------------------------------------------- Tools
@mcp.tool()
def list_formats(ctx: MCPContext = None) -> str:
    """List the supported file formats and the options that can be passed to describe_file / value_counts."""
    def fn():
        lines = []
        for f in formats.REGISTRY:
            lines.append(f"[{f.name}] {f.description}" + (" (supports value_counts, shape_counts)" if f.load_table else ""))
            for k, v in f.options.items():
                lines.append(f"    options.{k}: {v}")
        return "\n".join(lines)
    return _run("list_formats", {}, fn, ctx)


@mcp.tool()
def list_files(path: str = "", recursive: bool = False, max_entries: int = 300, sort: str = "name",
               ctx: MCPContext = None) -> str:
    """List files under DATA_ROOT (like ls), showing each file's size, modification time and format.

    Sample IDs in file names are replaced with <ID>, and names of the same shape are grouped and shown as a count
    with the oldest – newest modification time. A folder's time is the newest of the folder and anything inside it.
    Symlinks are marked "link" and show their target's size and time.
    path is relative to DATA_ROOT (e.g. "Transcriptome", "projects/project1/summary").
    sort: "name" (default) or "mtime" (newest first). For exact sizes, symlink targets and checksums use file_info.
    """
    def fn():
        if sort not in ("name", "mtime"):
            raise UserError('sort must be "name" or "mtime".')
        g = CTX.guard
        root = safe_path(path, DATA_ROOT)
        by_dir = _docs_by_dir(_doc_patterns())
        docs = {d for ds in by_dir.values() for d in ds}
        entries = [root] if root.is_file() else (root.rglob("*") if recursive else root.iterdir())
        newest = fileinfo.Newest()
        # (kind, shown name, tag) -> [(size, mtime, complete)]
        groups: dict[tuple[str, str, str], list[tuple[int, float, bool]]] = defaultdict(list)
        for p in entries:
            rel = Path(p.name) if p == root else p.relative_to(root)
            shown = "/".join(g.mask(part) for part in rel.parts)
            link = p.is_symlink()
            if p.is_dir():
                t, complete = newest(p)
                groups[("dir ", shown + "/", "link" if link else "")].append((0, t, complete))
                continue
            try:
                st = p.stat()
            except OSError:  # broken symlink (e.g. its target is outside the mounted data)
                groups[("file", shown, "broken link")].append((0, p.lstat().st_mtime, True))
                continue
            fmt = formats.detect(p)
            tag = fmt.name if fmt else "unsupported"
            if link:
                tag += ", link"
            if p in docs:
                tag += ", doc: read_doc"
            else:
                near = [g.mask(d.name) for d in _docs_next_to(p, by_dir)]
                if near:
                    tag += ", described in " + ", ".join(near)
            groups[("file", shown, tag)].append((st.st_size, st.st_mtime, True))
        order = (lambda kv: kv[0][1]) if sort == "name" else (lambda kv: (-max(t for _, t, _ in kv[1]), kv[0][1]))
        lines = []
        for (kind, name, tag), items in sorted(groups.items(), key=order):
            n = len(items)
            when = fileinfo.fmt_range([t for _, t, _ in items], partial=not all(c for _, _, c in items))
            if kind == "dir ":
                lines.append(f"dir   {name}" + (f"  ×{n}" if n > 1 else "") + f"  {when}" + (f"  [{tag}]" if tag else ""))
            else:
                sizes = [s for s, _, _ in items]
                size = "?" if tag == "broken link" else (
                    f"×{n}  total {fmt_size(sum(sizes))}" if n > 1 else fmt_size(sizes[0]))
                lines.append(f"file  {name}  {size}  {when}  [{tag}]")
        head = f"{path or '.'}: {len(lines)} entries (times: modified; folders: newest inside)"
        if len(lines) > max_entries:
            lines = lines[:max_entries] + [f"… and {len(lines) - max_entries} more"]
        return "\n".join([head, *lines])
    return _run("list_files", {"path": path, "recursive": recursive, "sort": sort}, fn, ctx)


@mcp.tool()
def file_info(path: str, checksum: bool = False, same_as: str = "", ctx: MCPContext = None) -> str:
    """File metadata for any file or folder, whatever its format: exact size in bytes, modification time (mtime),
    change time (ctime), and for a symlink its target (relative to DATA_ROOT) with the target's size and times.
    For a folder: its own time and the newest time of anything inside.

    same_as="<other path>": whether the two files have identical contents (sha256 of both; slow for large files).
    checksum=true adds the sha256 itself. A hash can by chance contain a string the final ID check withholds;
    use same_as to compare files.
    """
    def fn():
        real = safe_path(path, DATA_ROOT)
        lex = fileinfo.lexical(path, DATA_ROOT, real)
        lines = fileinfo.info_lines(lex, real, DATA_ROOT, CTX.guard.mask, checksum, MAX_CHECKSUM_GB)
        if same_as:
            other = safe_path(same_as, DATA_ROOT)
            if real.is_dir() or other.is_dir():
                raise UserError("same_as compares two files, not folders.")
            same = (real == other or (real.stat().st_size == other.stat().st_size and
                    fileinfo.sha256(real, MAX_CHECKSUM_GB) == fileinfo.sha256(other, MAX_CHECKSUM_GB)))
            shown = fileinfo.shown_rel(fileinfo.lexical(same_as, DATA_ROOT, other), DATA_ROOT, CTX.guard.mask)
            lines.append(f"same contents as {shown}: {'yes' if same else 'no'}"
                         + (" (sizes differ)" if real.stat().st_size != other.stat().st_size else ""))
        return "\n".join(lines)
    return _run("file_info", {"path": path, "checksum": checksum, "same_as": same_as}, fn, ctx)


@mcp.tool()
def describe_file(path: str, options: dict[str, str] | None = None, columns: str = "",
                  ctx: MCPContext = None) -> str:
    """Return a summary of a file. The format is auto-detected (or set explicitly with options {"format": "table"}).

    For tables: row count, column types, missing rate and unique count. Numeric distributions require
    at least STATS_MIN_N finite observations and sufficient distinct IDs where available.
    columns: only these columns of a table or .rds (comma-separated names or parts of names; the same as
    options {"columns": ...}). Per-format options (delimiter, etc.) are listed by list_formats.
    """
    def fn():
        opts = dict(options or {})
        if columns:
            if opts.get("columns") and opts["columns"] != columns:
                raise UserError("columns is given twice with different values (as an argument and in options).")
            opts["columns"] = columns
        p = safe_path(path, DATA_ROOT)
        if p.is_dir():
            raise UserError("This is a directory. Use list_files instead.")
        near = _docs_next_to(p, _docs_by_dir(_doc_patterns()))
        hint = "Documentation: " + ", ".join(f'read_doc("{CTX.guard.mask(_rel(d))}")' for d in near) if near else ""
        try:
            fmt = _resolve_format(p, opts)
            if opts.get("columns") and "columns" not in fmt.options:
                raise UserError(f"The {fmt.name} format has no columns option (only tables and .rds files have it).")
            out = fmt.describe(p, CTX, opts)
        except UserError as e:  # still say what the file is (size, times, symlink target)
            try:
                lex = fileinfo.lexical(path, DATA_ROOT, p)
            except UserError:
                lex = p
            info = fileinfo.info_lines(lex, p, DATA_ROOT, CTX.guard.mask)
            raise UserError("\n".join([str(e), *([hint] if hint else []), "", "File info:", *info])) from None
        return f"{out}\n{hint}" if hint else out
    return _run("describe_file", {"path": path, "options": options, "columns": columns}, fn, ctx)


@mcp.tool()
def value_counts(path: str, column: str, top: int = 30, options: dict[str, str] | None = None,
                 ctx: MCPContext = None) -> str:
    """Frequency table for one column. Categories with counts below MIN_CELL are merged into an "(other: N categories)" row. ID columns are not allowed. In age columns, ages above 89 are never shown as a category (they count in "(other)")."""
    def fn():
        opts = dict(options or {})
        p = safe_path(path, DATA_ROOT)
        fmt = _resolve_format(p, opts)
        if fmt.load_table is None:
            raise UserError(f"Format {fmt.name} cannot be read as a table, so value_counts is not available.")
        df = fmt.load_table(p, CTX, opts)
        if column not in df.columns:
            raise UserError("No such column (check column names with describe_file).")
        if is_id_column(df, column, CTX):
            raise UserError("Frequencies cannot be returned for ID columns.")
        vc = df[column].astype("string").fillna("<NA>").value_counts()
        age_max = age_limit(column, CTX)  # ages above the limit (89) are never shown as a category
        shown, rest_n, rest_k = [], 0, 0
        for v, n in vc.items():
            if (n >= CTX.min_cell and not CTX.guard.contains_id(v) and len(shown) < top
                    and not (age_max is not None and above_age(v, age_max))):
                shown.append(f"{v}\t{n}")
            else:
                rest_n += n
                rest_k += 1
        lines = [f"{column}: {len(df)} rows total, {len(vc)} categories", *shown]
        if rest_k:
            lines.append(f"(other: {rest_k} categories)\t{small(rest_n, CTX)}")
        return "\n".join(lines)
    return _run("value_counts", {"path": path, "column": column, "top": top, "options": options}, fn, ctx)


@mcp.tool()
def shape_counts(path: str, columns: str = "", mode: str = "columns", top: int = 10,
                 options: dict[str, str] | None = None, ctx: MCPContext = None) -> str:
    """How values are written, without the values: counts of value shapes per column (or per line).

    A shape turns each run of letters into A and each run of digits into 9 and keeps other characters
    (12.5 -> 9.9, 3e-05 -> 9e-9, chr1 -> A9, <0.01 -> <9.9); NA, NaN, NULL, TRUE/FALSE are kept, (empty) is an
    empty string. Use it to see mixed types, missing-value codes, number formats and ID formats.
    Shapes found in fewer than MIN_CELL rows are merged into "(other)".
    - mode="columns" (default): per column of a file readable as a table; csv/tsv cells are read as written.
      columns: only these columns (comma-separated names or parts of names). top: shapes shown per column.
    - mode="lines": whole lines of a plain or gzipped text file, split at tabs or commas (options.sep to choose),
      to see delimiters, quoting, comment/header lines, ragged rows and Windows line endings.
      options.max_lines: lines read (default 200000).
    """
    def fn():
        opts = dict(options or {})
        p = safe_path(path, DATA_ROOT)
        if p.is_dir():
            raise UserError("This is a directory. Use list_files instead.")
        n = max(1, min(int(top), 100))
        if mode == "lines":
            return shapes.shape_lines(p, CTX, opts, top=20 if top == 10 else n)  # lines: 20 shapes by default
        if mode != "columns":
            raise UserError('mode must be "columns" or "lines".')
        fmt = _resolve_format(p, opts)
        if fmt.load_table is None:
            raise UserError(f'Format {fmt.name} cannot be read as a table; try mode="lines" for text files.')
        df = fmt.load_table(p, CTX, {**opts, "_as_text": "1"})
        return shapes.shape_columns(df, CTX, CTX.guard.mask(p.name), columns=columns, top=n)
    return _run("shape_counts", {"path": path, "columns": columns, "mode": mode, "top": top,
                                 "options": options}, fn, ctx)


@mcp.tool()
def read_summary(project: str, filename: str, ctx: MCPContext = None) -> str:
    """Return the contents of an aggregate file in projects/<project>/summary/ (.csv, .tsv, .txt, .md, .json, or gzipped).

    Intended for reading files written by the analysis pipeline, such as tables of eGene counts.
    Files containing anything that looks like a sample ID are not returned (checked strictly, including short numeric IDs).
    """
    def fn():
        base = safe_path(f"projects/{project}/summary", DATA_ROOT)
        p = safe_path(filename, base)
        text, ext = _read_text(p, SUMMARY_EXT, MAX_SUMMARY_MB, "MAX_SUMMARY_MB")
        if CTX.guard.text_has_id(text, strict=True):
            raise UserError("Cannot return this file because it contains strings that look like sample IDs. Check the script that wrote it.")
        RULES.check_text(text, ext)
        return text
    return _run("read_summary", {"project": project, "filename": filename}, fn, ctx)


@mcp.tool()
def read_doc(path: str = "", search: str = "", offset: int = 0, ctx: MCPContext = None) -> str:
    """Read documentation the data owner has allowlisted (meta/docs.txt): codebooks, phenotype catalogs, READMEs.

    - read_doc()                       lists the allowlisted docs with what each group is
    - read_doc(file)                   returns the file (from line `offset`; long files are paged)
    - read_doc(file, search="tau")     returns only the header line and lines containing the word (case-insensitive)
    - read_doc(folder, search="tau")   searches every allowlisted doc under the folder ("" = all of them)
    Files that contain anything that looks like a sample ID are not returned.
    """
    def fn():
        g = CTX.guard
        pats = _doc_patterns()
        if not pats:
            raise UserError("No docs are allowlisted (meta/docs.txt is missing or empty).")
        target = safe_path(path, DATA_ROOT)
        word = search.strip().lower()
        budget = MAX_RETURN_CHARS - 500

        if target.is_dir() and not word:  # list the allowlisted docs
            lines = [f"Allowlisted docs{' under ' + path if path else ''}:"]
            for pat, label in pats:
                files = [f for f in _doc_files([(pat, label)]) if f.parent == target or target in f.parents]
                if not files:
                    continue
                lines.append(f"\n[{label or pat}] {pat}  ({len(files)} files)")
                lines += [f"  {g.mask(_rel(f))}" for f in files[:200]]
                if len(files) > 200:
                    lines.append(f"  … and {len(files) - 200} more")
            if len(lines) == 1:
                lines.append("(none)")
            lines.append("\nRead one with read_doc(path), or search all with read_doc(folder, search=word).")
            return "\n".join(lines)

        if target.is_dir():  # search every allowlisted doc under the folder
            out, used, hits = [], 0, 0
            for f in _doc_files(pats, under=target):
                try:
                    rows = _doc_text(f).splitlines()
                except UserError as e:
                    out.append(f"== {g.mask(_rel(f))}: skipped ({e})")
                    continue
                found = [r for r in rows[1:] if word in r.lower()]
                if not found:
                    continue
                hits += len(found)
                block = [f"== {g.mask(_rel(f))} ({len(found)} lines)", rows[0], *found]
                size = sum(len(b) + 1 for b in block)
                if used + size > budget:
                    out.append("…(more matches not shown: search a narrower folder or word, or read one file)")
                    break
                out += block
                used += size
            return "\n".join([f'"{search}": {hits} matching lines', *out])

        asked = os.path.normpath(path.strip("/"))
        if not _is_doc(asked, pats) and not _is_doc(_rel(target), pats):
            raise UserError("This file is not an allowlisted doc. read_doc() lists the docs that can be read.")
        rows = _doc_text(target).splitlines()
        if word:
            found = [r for r in rows[1:] if word in r.lower()]
            body = [f'"{search}": {len(found)} of {len(rows) - 1} lines match', rows[0] if rows else "", *found]
            text = "\n".join(body)
            return text if len(text) <= budget else text[:budget] + "\n…(truncated: use a narrower search word)"
        start = max(0, offset)
        shown, used = [], 0
        for r in rows[start:]:
            if used + len(r) + 1 > budget:
                break
            shown.append(r)
            used += len(r) + 1
        end = start + len(shown)
        head = f"lines {start}-{end - 1} of {len(rows)}" + (
            f" (more: read_doc(path, offset={end}))" if end < len(rows) else "")
        if start > 0 and rows:
            shown.insert(0, rows[0])
        return "\n".join([head, *shown])
    return _run("read_doc", {"path": path, "search": search, "offset": offset}, fn, ctx)


def _refuse_if_writable(root: Path) -> None:
    """Exit if the data directory is writable, to catch a mount that is missing :ro."""
    try:
        with tempfile.TemporaryFile(dir=root):
            pass
    except OSError:
        return
    raise SystemExit(f"Refusing to start: {root} is writable. Mount the data read-only (e.g. ../Data:/data:ro).")


def startup_message() -> str:
    """What the server runs with, for its log (lab.sh stats logs)."""
    return (f"airlock-stats: privacy rules {', '.join(str(p) for p in RULES.paths)}; "
            f"ID columns {', '.join(sorted(CTX.id_columns))}; minimum cell {CTX.min_cell}; "
            f"minimum numeric support {CTX.numeric_minimum}; sample ID list {SAMPLE_ID_FILE}")


if __name__ == "__main__":
    _refuse_if_writable(DATA_ROOT)
    print(startup_message(), file=sys.stderr, flush=True)
    mcp.run(
        transport="streamable-http",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=ALLOWED_HOSTS,
            allowed_origins=[],
        ),
    )
