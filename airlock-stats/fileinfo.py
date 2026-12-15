"""File metadata for list_files, file_info and describe_file: times, exact size, symlinks, checksums.

Everything here is file-level, not sample-level. File contents are read only for a checksum, on request.
Paths are shown relative to DATA_ROOT with each part passed through guard.mask, like names in list_files,
so a symlink target never shows a host path or a sample ID.
Times are local time with the time zone name (the container sets TZ, see Dockerfile).
"""

from __future__ import annotations

import hashlib
import os
import time
from collections.abc import Callable
from pathlib import Path

from common import fmt_size
from airlock_core.guard import UserError

WALK_LIMIT = 100_000  # entries read per call to find the newest time inside folders


def fmt_time(t: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(t))


def fmt_range(times: list[float], partial: bool = False) -> str:
    """One time, or "oldest – newest". partial: some folders were not read to the end (newest is a lower bound)."""
    lo, hi = min(times), max(times)
    ge = "≥ " if partial else ""
    return f"{ge}{fmt_time(hi)}" if int(lo) == int(hi) else f"{fmt_time(lo)} – {ge}{fmt_time(hi)}"


def shown_rel(p: Path, root: Path, mask: Callable[[str], str]) -> str:
    rel = p.relative_to(root)
    return "/".join(mask(part) for part in rel.parts) or "."


class Newest:
    """Newest modification time of a folder and anything below it, shared by all folders of one call.

    Each entry is read once per call (results are memoized), and at most `limit` entries in total.
    Symlinked files count with their target's time; symlinked folders below the first one are not entered
    (their own time counts), so link loops cannot recurse.
    """

    def __init__(self, limit: int = WALK_LIMIT):
        self.left = limit
        self.memo: dict[str, tuple[float, bool]] = {}

    def __call__(self, d: Path) -> tuple[float, bool]:
        """(newest time, complete). complete is False when the entry limit was reached inside d."""
        key = str(d)
        if key in self.memo:
            return self.memo[key]
        try:
            best = d.stat().st_mtime
        except OSError:
            return 0.0, True
        try:
            with os.scandir(d) as it:
                entries = list(it)
        except OSError:  # unreadable folder: its own time only
            entries = []
        complete = True
        for e in entries:
            if self.left <= 0:
                complete = False
                break
            self.left -= 1
            try:
                if e.is_dir(follow_symlinks=False):
                    t, c = self(Path(e.path))
                    complete = complete and c
                else:
                    t = e.stat().st_mtime
            except OSError:  # broken link: its own time
                try:
                    t = e.stat(follow_symlinks=False).st_mtime
                except OSError:
                    continue
            best = max(best, t)
        self.memo[key] = (best, complete)
        return best, complete


def sha256(p: Path, max_gb: float) -> str:
    size = p.stat().st_size
    if size > max_gb * 1024 ** 3:
        raise UserError(f"File is too large for a checksum (limit {max_gb:g} GB; adjustable via MAX_CHECKSUM_GB).")
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def lexical(path: str, root: Path, real: Path) -> Path:
    """The path as asked (symlinks not followed), for lstat. real is safe_path's result for the same path."""
    rel = os.path.normpath(str(path).strip("/") or ".")
    lex = root / rel
    if rel.startswith("..") or lex.resolve() != real:
        raise UserError("Use a path without '..' (relative to DATA_ROOT).")
    return lex


def info_lines(lex: Path, real: Path, root: Path, mask: Callable[[str], str],
               checksum: bool = False, max_checksum_gb: float = 50) -> list[str]:
    """file_info fields. lex: the path as asked; real: the same path with symlinks resolved (inside root)."""
    st = real.stat()
    lines = [shown_rel(lex, root, mask)]
    if lex.is_symlink():
        lines.append(f"symlink to: {shown_rel(real, root, mask)}  (the link itself: modified "
                     f"{fmt_time(lex.lstat().st_mtime)}; the fields below are the target's)")
    elif lex != real:
        lines.append(f"inside a linked folder; real path: {shown_rel(real, root, mask)}")
    if real.is_dir():
        newest, complete = Newest()(real)
        lines += ["type: folder",
                  f"modified: {fmt_time(st.st_mtime)} (the folder itself: entries added, removed or renamed)",
                  f"newest inside: {'' if complete else '≥ '}{fmt_time(newest)}"
                  + ("" if complete else f" (stopped after {WALK_LIMIT} entries)")]
        if checksum:
            lines.append("sha256: not available for folders")
        return lines
    lines += ["type: file",
              f"size: {st.st_size} bytes ({fmt_size(st.st_size)})",
              f"modified (mtime): {fmt_time(st.st_mtime)}",
              f"changed (ctime): {fmt_time(st.st_ctime)} (content or metadata, e.g. permissions or a move)"]
    if checksum:
        lines.append(f"sha256: {sha256(real, max_checksum_gb)}")
    return lines
