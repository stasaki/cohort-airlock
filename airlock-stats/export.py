"""Export a project's summary/ to Projects/<project>/results/: copy only the files read_summary would return.

`lab.sh export` runs this in the airlock-stats image without network. Projects/ is what the project's Claude
sees (and it has internet access, e.g. to query AlphaGenome with an exported variant list), so the export lets
through exactly what Claude could already read with read_summary:

- text files (.csv .tsv .txt .md .json, optionally gzipped) within MAX_SUMMARY_MB
- with no sample-ID-like strings in the content (strict check, short IDs included) or long IDs in the name
- passing the privacy rules (base and profile: age, year, forbidden columns, per-person tables)

Anything else (Parquet, RDS, images, symlinks, failing files) is not copied, and a line says why. The checks
are the ones in server.py, imported rather than repeated, so the two cannot drift apart. Files are copied
over older exports of the same name; nothing in the destination is deleted.

Usage:
    python export.py SUMMARY_DIR OUT_DIR [SUBFOLDER...]
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import server
from airlock_core.guard import UserError


def export(src: Path, out: Path, subdirs: list[str]) -> tuple[int, int]:
    guard = server.CTX.guard
    guard.ensure()
    roots = [src / d for d in subdirs] if subdirs else [src]
    copied = skipped = 0
    for root in roots:
        if not root.is_dir():
            print(f"missing  {guard.mask(str(root.relative_to(src)))}: no such folder in summary/")
            skipped += 1
            continue
        for dirpath, dirnames, filenames in os.walk(root):  # does not follow symlinked folders
            d = Path(dirpath)
            for name in sorted(dirnames):
                if (d / name).is_symlink():
                    print(f"skipped  {guard.mask(str((d / name).relative_to(src)))}/: symlink")
                    skipped += 1
            for name in sorted(filenames):
                p = d / name
                rel = str(p.relative_to(src))
                shown = guard.mask(rel)
                if p.is_symlink():
                    print(f"skipped  {shown}: symlink")
                    skipped += 1
                    continue
                if guard.text_has_id(rel, strict=False):  # long IDs only: short ones equal ordinary numbers in names
                    print(f"skipped  {shown}: the name looks like it holds a sample ID")
                    skipped += 1
                    continue
                try:
                    text, ext = server._read_text(p, server.SUMMARY_EXT, server.MAX_SUMMARY_MB, "MAX_SUMMARY_MB")
                    if guard.text_has_id(text, strict=True):
                        raise UserError("contains strings that look like sample IDs")
                    server.RULES.check_text(text, ext)
                except UserError as e:
                    print(f"skipped  {shown}: {e}")
                    skipped += 1
                    continue
                dest = out / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.is_symlink():  # replace a link rather than write through it
                    dest.unlink()
                dest.write_bytes(p.read_bytes())
                copied += 1
    return copied, skipped


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__.strip().splitlines()[-1].strip(), file=sys.stderr)
        return 2
    src, out, subdirs = Path(argv[1]), Path(argv[2]), argv[3:]
    for s in subdirs:
        if s.startswith("/") or ".." in Path(s).parts:
            print(f"error: {s}: give a folder inside summary/", file=sys.stderr)
            return 2
    try:
        copied, skipped = export(src, out, subdirs)
    except UserError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"exported {copied} file(s) from summary/; {skipped} not exported")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
