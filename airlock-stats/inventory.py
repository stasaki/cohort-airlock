"""Inventory of folders, safe to show to Claude: for restructuring them, or auditing Projects for real data.

Writes two files to OUT_DIR:
  inventory.tsv       sample IDs in paths replaced with <ID>; this is the one to give to Claude
  inventory_full.tsv  the same rows with real paths (mode 0600); stays on the real-data side. Plans made
                      from inventory.tsv refer to rows by `key`, and this file maps keys back to paths.

Rows (`kind`):
  file     one per file
  dir      a folder with more than --max-files files, summarized: count, size, formats, and IDs found
           in a sample of its files
  symlink  a symbolic link (not followed), with its target masked
  git      a git repository: what its whole history holds (files since deleted, files containing IDs)
  error    a folder that could not be read

Folders of installed packages and caches (node_modules, __pycache__, .venv, site-packages, catboost_info,
conda environments, ...; see SKIP_DIRS) are not walked: each gets one `dir` row for its whole tree, with a few of
its files read, like a large folder. --skip NAME adds a folder name; --no-skip walks everything.

ID columns are counts of distinct ID-like tokens, never the IDs:
  ids_long   IDs of MIN_ID_LEN_FOR_SUBSTRING or more characters, whole or inside a token: a strong signal
  ids_short  shorter IDs as whole tokens: weak, since ordinary numbers can be equal to them
  id_in_name whether the name contains an ID (short IDs included; also split at . _ - so "17_rna.bam" counts)
Only the first --peek-mb MB of each file is read (gzip is decompressed). Files with NUL bytes in the first 8 KB
(BAM, CRAM, RDS, Parquet, HDF5, ...) are not scanned and show read=binary: judge those by format and location.
Progress goes to stderr every few seconds, with IDs in folder names masked.

Usage: python inventory.py OUT_DIR ROOT[=LABEL] [ROOT[=LABEL] ...] [--max-files 50] [--peek-mb 2]
                          [--skip NAME ...] [--no-skip]
LABEL is how the root is written in the output (e.g. its path on the host). SAMPLE_ID_FILE gives the ID list.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import os
import re
import subprocess
import sys
import time
import zlib
from collections import Counter
from datetime import datetime
from pathlib import Path

from airlock_core import settings
from airlock_core.guard import IdGuard, UserError, norm

TOKEN = re.compile(r"[\s,;\"'`|/\\()\[\]{}:=<>]+")
NAME_PART = re.compile(r"[._\-\s]+")
COMPRESSION = {".gz", ".bgz", ".bz2", ".zst", ".xz"}
SAMPLE_IN_DIR = 10
BINARY_PEEK = 8192
SKIP_DIRS = {"node_modules", "__pycache__", ".venv", "venv", "site-packages", "catboost_info",
             ".ipynb_checkpoints", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".Rproj.user",
             ".snakemake", ".nextflow", ".cache", "renv"}
PROGRESS_SECONDS = 10
GIT_CHUNK = 500
COLUMNS = ["key", "root", "kind", "path", "format", "size_bytes", "n_files", "modified",
           "id_in_name", "ids_long", "ids_short", "read", "note"]


class Ids:
    """ID matching for whole files, with the same rules as IdGuard.contains_id / text_has_id(strict=True),
    but reporting which distinct IDs were found (long and short separately) instead of just yes or no."""

    def __init__(self, guard: IdGuard):
        self.guard = guard
        self.all = guard._ids
        self.long = guard._long

    def find(self, text: str) -> tuple[set[str], set[str]]:
        """(long, short): distinct normalized tokens that are or contain long IDs, and that are short IDs."""
        long, short = set(), set()
        for tok in set(TOKEN.split(text)):
            n = norm(tok)
            if not n:
                continue
            if n in self.all:
                (long if n in self.long else short).add(n)
            elif self.guard._has_long_id(n):
                long.add(n)
        return long, short

    def name_has_id(self, name: str) -> bool:
        parts = [p for p in NAME_PART.split(name) if p]
        return self.guard.contains_id(name) or any(self.guard.is_id(p) for p in parts)

    def mask_name(self, name: str) -> str:
        if not self.name_has_id(name):
            return name
        ext = ""
        for s in reversed(Path(name).suffixes[-2:]):
            if not re.fullmatch(r"\.[A-Za-z0-9]{1,8}", s) or self.name_has_id(s[1:]):
                break
            ext = s + ext
        return "<ID>" + ext

    def mask_path(self, path: str) -> str:
        return "/".join(self.mask_name(c) for c in path.split("/"))


def file_format(name: str) -> str:
    sfx = [s.lower() for s in Path(name).suffixes]
    if not sfx:
        return name if name in {"Makefile", "Snakefile", "Dockerfile", "Containerfile"} else ""
    if sfx[-1] in COMPRESSION and len(sfx) > 1:
        return sfx[-2][1:] + sfx[-1]
    return sfx[-1][1:]


def scan(ids: Ids, path: Path, size: int, peek: int) -> tuple[str, set[str], set[str]]:
    """Read the start of a file and find IDs in it: (how it was read, long IDs, short IDs)."""
    if size == 0:
        return "empty", set(), set()
    try:
        with open(path, "rb") as f:
            gz = f.read(2) == b"\x1f\x8b"
        with (gzip.open(path, "rb") if gz else open(path, "rb")) as f:
            data = f.read(BINARY_PEEK)
            if b"\x00" in data:  # decide from the start, without reading (or decompressing) more
                return "binary", set(), set()
            data += f.read(peek + 1 - len(data))
    except Exception:  # unreadable, truncated gzip, ...: the message could hold a path, so drop it
        return "unreadable", set(), set()
    how = ("gzip text" if gz else "text") + (f" (first {peek // 2**20} MB)" if len(data) > peek else "")
    long, short = ids.find(data[:peek].decode("utf-8", "replace"))
    return how, long, short


def date(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def git_note(ids: Ids, repo: Path, peek: int, progress: "Progress | None" = None) -> str:
    """Summary of everything a repository's history holds, including files deleted since."""
    def git(*args, data: bytes | None = None) -> bytes:
        return subprocess.run(["git", "-c", "safe.directory=*", "-C", str(repo), *args],
                              input=data, capture_output=True, check=True).stdout
    try:
        commits = int(git("rev-list", "--all", "--count").strip() or b"0")
        sha_path: dict[str, str] = {}
        for line in git("rev-list", "--all", "--objects").decode("utf-8", "replace").splitlines():
            sha, _, p = line.partition(" ")
            if p:
                sha_path.setdefault(sha, p)
        check = git("cat-file", "--batch-check=%(objectname) %(objecttype) %(objectsize)",
                    data="".join(s + "\n" for s in sha_path).encode())
        blobs = {}
        for line in check.decode().splitlines():
            sha, kind, size = line.split()
            if kind == "blob":
                blobs[sha] = int(size)
        small = [s for s, size in blobs.items() if size <= peek]
        with_long = short_only = 0
        if progress:
            progress.say(f"git history of {progress.where(repo)}: {len(small)} file versions", force=True)
        for i in range(0, len(small), GIT_CHUNK):
            if progress:
                progress.say(f"git history: {i} of {len(small)} file versions read")
            out = git("cat-file", "--batch", data="".join(s + "\n" for s in small[i:i + GIT_CHUNK]).encode())
            pos = 0
            while pos < len(out):
                nl = out.index(b"\n", pos)
                size = int(out[pos:nl].split()[2])
                body = out[nl + 1:nl + 1 + size]
                pos = nl + 1 + size + 1
                if body[:2] == b"\x1f\x8b":
                    try:
                        body = zlib.decompressobj(31).decompress(body, peek)
                    except zlib.error:
                        continue
                if b"\x00" in body[:8192]:
                    continue
                long, short = ids.find(body.decode("utf-8", "replace"))
                with_long += bool(long)
                short_only += bool(short) and not long
    except FileNotFoundError:
        return "git is not installed; history not checked"
    except (subprocess.CalledProcessError, ValueError, IndexError):
        return "git failed; history not checked"
    paths = {sha_path[s] for s in blobs}
    gone = sum(not (repo / p).exists() for p in paths)
    named = sum(any(ids.name_has_id(c) for c in p.split("/")) for p in paths)
    top = Counter(ids.mask_name(p.split("/")[0]) + "/" if "/" in p else "(top level)" for p in paths)
    tops = ", ".join(f"{k} {v}" for k, v in top.most_common(8))
    large = len(blobs) - len(small)
    return (f"commits {commits}; files in history {len(paths)} ({gone} no longer in the folder); "
            f"files over {peek // 2**20} MB {large}; files with long IDs {with_long}, short IDs only {short_only}; "
            f"paths with IDs in names {named}; top folders: {tops}")


class Progress:
    """Prints how far the scan is to stderr every PROGRESS_SECONDS, with IDs in folder names masked."""

    def __init__(self, ids: Ids, root: Path, label: str):
        self.ids, self.root, self.label = ids, root, label
        self.files = self.dirs = 0
        self.last = time.monotonic()

    def where(self, path: Path) -> str:
        rel = os.path.relpath(path, self.root)
        return self.ids.mask_path(self.label if rel == "." else f"{self.label}/{rel}")

    def say(self, msg: str, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self.last >= PROGRESS_SECONDS:
            self.last = now
            print(f"inventory: {msg}", file=sys.stderr, flush=True)

    def step(self, here: Path) -> None:
        self.say(f"{self.files} files read, {self.dirs} folders; now in {self.where(here)}")


def is_skipped(path: Path, skip: set[str]) -> bool:
    """Folders of installed packages or caches: named in skip, or a conda environment (has conda-meta/)."""
    if path.is_symlink():
        return False
    return path.name in skip or (bool(skip) and (path / "conda-meta").is_dir())


def inventory(ids: Ids, root: Path, label: str, max_files: int, peek: int,
              skip: set[str] = frozenset()) -> list[dict]:
    rows: list[dict] = []
    real_root = os.path.realpath(root)
    progress = Progress(ids, root, label)

    def add(kind, rel, **cols):
        rows.append({"root": label, "kind": kind, "path": rel, **cols})

    def symlink(full: Path, rel: str):
        target = os.readlink(full)
        outside = not os.path.realpath(full).startswith(real_root + os.sep)
        add("symlink", rel, id_in_name=_yn(ids.name_has_id(full.name)),
            note=("-> " + ids.mask_path(target)) + (" (points outside the scanned folder)" if outside else ""))

    def error(e: OSError):
        add("error", os.path.relpath(e.filename, root) if e.filename else "?", note="could not be read")

    def summarize(rel_dir: str, files: list[tuple[Path, int, float]], links: list[str], note: str = ""):
        """One `dir` row for many files: count, size, formats, IDs in names, and IDs in a sample of them."""
        fmts = Counter(ids.mask_name(file_format(f.name)) for f, _, _ in files)
        picked = [files[round(i * (len(files) - 1) / (SAMPLE_IN_DIR - 1))]
                  for i in range(SAMPLE_IN_DIR)] if len(files) > SAMPLE_IN_DIR else files
        long, short, how = set(), set(), Counter()
        for f, size, _ in picked:
            h, lo, sh = scan(ids, f, size, peek)
            long |= lo
            short |= sh
            how[h.split(" (")[0]] += 1
        progress.files += len(picked)
        newest = max((m for _, _, m in files), default=0.0)
        named = sum(ids.name_has_id(n) for n in [f.name for f, _, _ in files] + links)
        notes = [n for n in [note, f"{len(links)} symlinks" if links else ""] if n]
        add("dir", rel_dir, format=", ".join(f"{k or '(none)'} {v}" for k, v in fmts.most_common(5)),
            size_bytes=sum(sz for _, sz, _ in files), n_files=len(files), modified=date(newest) if newest else "",
            id_in_name=f"{named} of {len(files) + len(links)}", ids_long=len(long), ids_short=len(short),
            read=f"{len(picked)} of {len(files)} files read: " + ", ".join(f"{k} {v}" for k, v in how.most_common()),
            note="; ".join(notes))

    def summarize_tree(top: Path, rel_dir: str):
        files, links = [], []
        for dirpath, dirnames, filenames in os.walk(top, onerror=error):
            for name in filenames + [d for d in dirnames if (Path(dirpath) / d).is_symlink()]:
                full = Path(dirpath) / name
                if full.is_symlink():
                    links.append(name)
                    continue
                st = os.lstat(full)
                if full.is_file():
                    files.append((full, st.st_size, st.st_mtime))
        files.sort()
        kind = "conda environment" if (top / "conda-meta").is_dir() else "package or cache folder"
        summarize(rel_dir, files, links, note=f"{kind}: whole tree in one row, not walked")

    for dirpath, dirnames, filenames in os.walk(root, onerror=error):
        here = Path(dirpath)
        rel_dir = os.path.relpath(dirpath, root)
        rel = lambda name: name if rel_dir == "." else f"{rel_dir}/{name}"
        progress.dirs += 1
        progress.step(here)
        if ".git" in dirnames or ".git" in filenames:
            add("git", rel_dir, note=git_note(ids, here, peek, progress))
        dirnames[:] = sorted(d for d in dirnames if d != ".git")
        for d in [d for d in dirnames if (here / d).is_symlink()]:
            symlink(here / d, rel(d))
        for d in [d for d in dirnames if is_skipped(here / d, skip)]:
            progress.say(f"summarizing {progress.where(here / d)} without walking it", force=True)
            summarize_tree(here / d, rel(d))
            dirnames.remove(d)
        files = sorted(f for f in filenames if f != ".git")
        if len(files) > max_files:
            regular, links = [], []
            for f in files:
                if (here / f).is_symlink():
                    links.append(f)
                    continue
                st = os.lstat(here / f)
                regular.append((here / f, st.st_size, st.st_mtime))
            summarize(rel_dir, regular, links)
            continue
        for f in files:
            full = here / f
            if full.is_symlink():
                symlink(full, rel(f))
                continue
            st = os.lstat(full)
            if not full.is_file():
                continue
            how, long, short = scan(ids, full, st.st_size, peek)
            progress.files += 1
            add("file", rel(f), format=ids.mask_name(file_format(f)), size_bytes=st.st_size,
                modified=date(st.st_mtime), id_in_name=_yn(ids.name_has_id(f)),
                ids_long=len(long), ids_short=len(short), read=how)
        progress.step(here)
    progress.say(f"{label}: {progress.files} files read, {progress.dirs} folders", force=True)
    return rows


def _yn(b: bool) -> str:
    return "yes" if b else "no"


def write(path: Path, rows: list[dict], mode: int) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, COLUMNS, delimiter="\t", lineterminator="\n", restval="")
    w.writeheader()
    w.writerows(rows)
    path.write_text(buf.getvalue())
    path.chmod(mode)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("roots", nargs="+", help="ROOT or ROOT=LABEL")
    ap.add_argument("--max-files", type=int, default=50, help="folders with more files get one summary row")
    ap.add_argument("--peek-mb", type=int, default=2, help="how much of each file to read")
    ap.add_argument("--skip", action="append", default=[], metavar="NAME",
                    help=f"also summarize folders with this name without walking them (built in: {', '.join(sorted(SKIP_DIRS))})")
    ap.add_argument("--no-skip", action="store_true", help="walk every folder, including packages and caches")
    a = ap.parse_args(argv)
    guard = IdGuard(settings.sample_id_file(), settings.min_id_len())
    try:
        guard.ensure()
    except UserError as e:
        print(f"inventory: {e}", file=sys.stderr)
        return 1
    ids = Ids(guard)
    peek = a.peek_mb * 2**20
    full: list[dict] = []
    for spec in a.roots:
        root, _, label = spec.partition("=")
        if not Path(root).is_dir():
            print(f"inventory: not a folder: {root}", file=sys.stderr)
            return 1
        skip = set() if a.no_skip else SKIP_DIRS | set(a.skip)
        full += inventory(ids, Path(root), label or root, a.max_files, peek, skip)
    for i, r in enumerate(full, 1):
        r["key"] = f"r{i:06d}"
    masked = [{**r, "root": ids.mask_path(r["root"]), "path": ids.mask_path(r["path"])} for r in full]
    # Final check, as in server._run: every path part again with the name rules (short IDs included),
    # and the whole text for long IDs. Not strict on the whole text: sizes and counts may equal short IDs.
    parts = {c for r in masked for c in f"{r['root']}/{r['path']}".split("/") if not c.startswith("<ID>")}
    everything = "\n".join("\t".join(str(v) for v in r.values()) for r in masked)
    if any(ids.name_has_id(c) for c in parts) or guard.text_has_id(everything, strict=False):
        print("inventory: the masked list still looks like it contains IDs; nothing written", file=sys.stderr)
        return 1
    a.out_dir.mkdir(parents=True, exist_ok=True)
    write(a.out_dir / "inventory_full.tsv", full, 0o600)
    write(a.out_dir / "inventory.tsv", masked, 0o644)
    kinds = Counter(r["kind"] for r in full)
    flagged = sum(1 for r in full if r.get("ids_long")
                  or str(r.get("id_in_name", "")).split()[:1] not in ([], ["no"], ["0"]))
    print(f"{len(full)} rows: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items()))
          + f"; {flagged} with long IDs in content or IDs in names")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
