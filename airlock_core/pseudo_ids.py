"""Pseudo-IDs, so Claude can work on sample-level results without seeing real IDs.

Sample-level tables shown to Claude (QC metrics, PCs, kinship pairs, ...) use pseudo-IDs such as
P4821. Claude writes its decisions (e.g. exclude.txt) with pseudo-IDs, and the runner maps them
back to real IDs. The mapping file stays on the real-data side (e.g. Data/meta/pseudo_ids/<project>.tsv)
and must never be copied to Projects/.

- Numbers are drawn at random from a sparse range, so a pseudo-ID reveals neither the sort order
  of the real IDs nor the order in which samples were added.
- A mapping is fixed per project: existing samples keep their pseudo-ID, new samples are appended.
- Only IDs in the sample ID list get a pseudo-ID, so the ID guard can still catch every real ID.
- No pseudo-ID is issued that the ID guard would mistake for a real ID.
- Errors and CLI output never contain real IDs, so they are safe to paste to Claude.

Standard library only (plus airlock_core.guard), so the runner and host scripts can import it.

In runner code:
    from airlock_core.pseudo_ids import PseudoIdMap, read_id_list     # PYTHONPATH has the repo root (lab.sh run sets it)
    m = PseudoIdMap.load("/data/meta/pseudo_ids/project1.tsv")
    qc["sample"] = m.to_pseudo(qc["sample"])                    # before writing summary/
    exclude = m.to_real(read_id_list("/code/exclude.txt"))      # Claude's decisions -> real IDs

CLI (on the host, from the repository root; use host paths, e.g. ../Data/..., not the container's /data):
    python -m airlock_core.pseudo_ids assign  MAPPING IDS_FILE --sample-id-file F [--prefix P] [--width N]
    python -m airlock_core.pseudo_ids to-real MAPPING PSEUDO_FILE OUT_FILE

To add samples later, add them to the sample ID list, then rerun assign with the same MAPPING.
"""

from __future__ import annotations

import argparse
import csv
import os
import random
import re
import secrets
import sys
import tempfile
from pathlib import Path
from typing import Iterable

if __name__ == "__main__" and not __package__:  # run as a file (python airlock_core/pseudo_ids.py): find the core package
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from airlock_core import settings
from airlock_core.guard import IdGuard, UserError, norm

HEADER = ("real_id", "pseudo_id")
MIN_WIDTH = 4
MAX_WIDTH = 6  # up to ~1M numbers; enough room for ~100k samples at 10x sparsity
_PSEUDO = re.compile(r"([A-Za-z]+)(\d+)")


def read_id_list(path) -> list[str]:
    """One ID per line. Blank lines and lines starting with # are ignored."""
    lines = (l.strip() for l in Path(path).read_text().splitlines())
    return [l for l in lines if l and not l.startswith("#")]


class PseudoIdMap:
    def __init__(self, pairs: list[tuple[str, str]]):
        self.pairs = list(pairs)
        self._to_pseudo = {norm(r): p for r, p in self.pairs}
        self._to_real = {p.upper(): r for r, p in self.pairs}
        if len(self._to_pseudo) != len(self.pairs) or len(self._to_real) != len(self.pairs):
            raise UserError("The pseudo-ID mapping has duplicate entries. Fix the mapping file.")
        if not all(_PSEUDO.fullmatch(p) for _, p in self.pairs):
            raise UserError("The pseudo-ID mapping has malformed pseudo-IDs (expected letters then digits).")

    def __len__(self) -> int:
        return len(self.pairs)

    @classmethod
    def load(cls, path) -> PseudoIdMap:
        """Load a mapping. A missing file is an empty mapping (assign() creates it)."""
        path = Path(path)
        if not path.is_file():
            return cls([])
        with open(path, newline="") as f:
            rows = list(csv.reader(f, delimiter="\t"))
        if not rows or tuple(rows[0]) != HEADER:
            raise UserError(f"{path.name} is not a pseudo-ID mapping (expected header real_id<TAB>pseudo_id).")
        return cls([(r[0], r[1]) for r in rows[1:] if len(r) >= 2])

    def save(self, path) -> None:
        """Write atomically, readable by the owner only."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".tsv")  # mode 0o600
        try:
            with os.fdopen(fd, "w", newline="") as f:
                w = csv.writer(f, delimiter="\t", lineterminator="\n")
                w.writerow(HEADER)
                w.writerows(self.pairs)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise

    def to_pseudo(self, real_ids: Iterable) -> list[str]:
        out, missing = [], 0
        for r in real_ids:
            p = self._to_pseudo.get(norm(r))
            missing += p is None
            out.append(p)
        if missing:
            raise UserError(f"{missing} sample(s) have no pseudo-ID. Add them with `python -m airlock_core.pseudo_ids assign`.")
        return out

    def to_real(self, pseudo_ids: Iterable) -> list[str]:
        out, unknown = [], []
        for p in pseudo_ids:
            r = self._to_real.get(str(p).strip().upper())
            if r is None:
                unknown.append(str(p).strip())
            out.append(r)
        if unknown:
            # Only echo entries shaped like pseudo-IDs, in case a real ID was written by mistake.
            shown = [u for u in unknown if _PSEUDO.fullmatch(u)][:10]
            raise UserError(f"{len(unknown)} pseudo-ID(s) are not in the mapping"
                            + (f": {', '.join(shown)}" if shown else "") + ".")
        return out


def assign(mapping_path, real_ids: Iterable[str], guard: IdGuard | None, prefix: str = "P",
           width: int | None = None, rng: random.Random | None = None) -> tuple[PseudoIdMap, int]:
    """Add pseudo-IDs for real IDs not yet in the mapping. Returns (mapping, number added); does not save.

    guard should be the same sample ID list airlock-stats uses. It is only optional for tests.
    prefix and width only apply when the mapping is created; afterwards they are fixed.
    Pass a larger width up front if the project may grow far beyond its first batch.
    """
    m = PseudoIdMap.load(mapping_path)
    seen, new = set(m._to_pseudo), []
    for r in real_ids:
        k = norm(r)
        if k and k not in seen:
            seen.add(k)
            new.append(str(r).strip())
    if m.pairs and width is not None:
        existing = len(_PSEUDO.fullmatch(m.pairs[0][1]).group(2))
        if width != existing:
            raise UserError(f"This mapping already uses {existing}-digit pseudo-IDs; the width cannot change.")
    if not new:
        return m, 0
    if guard is not None:
        guard.ensure()
        unknown = sum(not guard.is_id(r) for r in new)
        if unknown:
            raise UserError(f"{unknown} ID(s) are not in the sample ID list. Add them there first, "
                            "so the ID guard can still catch them if they leak.")

    if m.pairs:  # keep the existing prefix and width so the format stays fixed
        parts = [_PSEUDO.fullmatch(p) for _, p in m.pairs]
        prefix, width = parts[0].group(1), len(parts[0].group(2))
        used = {int(x.group(2)) for x in parts}
    else:
        needed = max(MIN_WIDTH, len(str(10 * len(new))))  # range at least 10x the sample count
        width = needed if width is None else width
        if not needed <= width <= MAX_WIDTH:
            raise UserError(f"Width must be between {needed} and {MAX_WIDTH} for {len(new)} samples "
                            "(the range must be at least 10x the sample count).")
        used = set()

    candidates = [n for n in range(1, 10 ** width) if n not in used]
    (rng or secrets.SystemRandom()).shuffle(candidates)
    picked = []
    for n in candidates:
        p = f"{prefix}{n:0{width}d}"
        if guard is None or not guard.text_has_id(p, strict=True):
            picked.append(p)
            if len(picked) == len(new):
                break
    if len(picked) < len(new):
        raise UserError("Not enough free pseudo-IDs in this mapping's range. Start a new mapping file "
                        "with a larger --width (existing pseudo-IDs will change).")
    return PseudoIdMap(m.pairs + list(zip(new, picked))), len(new)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Manage pseudo-ID mappings. Output never contains real IDs.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("assign", help="add pseudo-IDs for the real IDs in IDS_FILE (one per line)")
    a.add_argument("mapping")
    a.add_argument("ids_file")
    a.add_argument("--sample-id-file", default=str(settings.sample_id_file()))
    a.add_argument("--prefix", default="P", help="only used when creating a new mapping")
    a.add_argument("--width", type=int, default=None,
                   help=f"digits in pseudo-IDs, {MIN_WIDTH}-{MAX_WIDTH}; only used when creating a new mapping. "
                        "Default: enough for 10x the first batch. Pass more if the project will grow a lot.")
    t = sub.add_parser("to-real", help="map pseudo-IDs in PSEUDO_FILE to real IDs and write them to OUT_FILE")
    t.add_argument("mapping")
    t.add_argument("pseudo_file")
    t.add_argument("out_file")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "assign":
            if not re.fullmatch(r"[A-Za-z]+", args.prefix):
                raise UserError("--prefix must be letters only.")
            if not Path(args.sample_id_file).is_file():
                raise UserError(f"Sample ID list not found at {args.sample_id_file}. "
                                "Pass --sample-id-file (on the host, the path inside your Data folder).")
            guard = IdGuard(Path(args.sample_id_file))
            m, added = assign(args.mapping, read_id_list(args.ids_file), guard,
                              prefix=args.prefix, width=args.width)
            if added:
                m.save(args.mapping)
            print(f"{len(m)} samples in {args.mapping} ({added} new)")
        else:
            m = PseudoIdMap.load(args.mapping)
            if not len(m):
                raise UserError(f"No mapping at {args.mapping}.")
            real = m.to_real(read_id_list(args.pseudo_file))
            Path(args.out_file).write_text("".join(f"{r}\n" for r in real))
            print(f"Wrote {len(real)} real IDs to {args.out_file}")
        return 0
    except UserError as e:
        print(f"Error: {e}", file=sys.stderr)
    except Exception as e:  # messages may contain real IDs, so print only the type name
        print(f"Error ({type(e).__name__}). Check the inputs; details are hidden because they may contain real IDs.",
              file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
