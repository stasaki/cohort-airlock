"""FASTQ (.fastq/.fq, optionally .gz/.bz2/.zst). Read names are never shown.

Reads are sampled from the start of the file (option max_reads); full=true streams the
whole file to count reads and bases.
"""

from __future__ import annotations

import bz2
import gzip
from itertools import islice
from pathlib import Path

import numpy as np

from common import WITHHELD, Context
from formats import Format, base_suffix, register
from formats._genostats import bool_option, frac, int_option, mean_line
from airlock_core.guard import UserError


def match(p: Path) -> bool:
    return base_suffix(p) in (".fastq", ".fq")


def _open(p: Path):
    with open(p, "rb") as f:
        magic = f.read(4)
    if magic[:2] == b"\x1f\x8b":
        return gzip.open(p, "rt", errors="replace")
    if magic[:3] == b"BZh":
        return bz2.open(p, "rt", errors="replace")
    if magic == b"\x28\xb5\x2f\xfd":
        import io
        import zstandard
        return io.TextIOWrapper(zstandard.ZstdDecompressor().stream_reader(open(p, "rb")), errors="replace")
    return open(p, errors="replace")


def _records(fh):
    while True:
        block = list(islice(fh, 4))
        if not block:
            return
        if len(block) < 4 or not block[0].startswith("@") or not block[2].startswith("+"):
            raise UserError("This does not look like a FASTQ file (expected 4-line records starting with @ and +).")
        yield block[0], block[1].rstrip("\n"), block[3].rstrip("\n")


def describe(p: Path, ctx: Context, opts: dict) -> str:
    lines = [f"{ctx.guard.mask(p.name)}: FASTQ"]
    if bool_option(opts, "full"):
        n = bases = 0
        with _open(p) as fh:
            for _, seq, _ in _records(fh):
                n += 1
                bases += len(seq)
        lines.append(f"reads (all): {n}, bases: {bases}")
        return "\n".join(lines)

    max_reads = int_option(opts, "max_reads", 100000, 2000000)
    lengths, mean_q, q30 = [], [], 0
    gc = n_bases = n_n = 0
    min_q = 255
    first_name = ""
    with _open(p) as fh:
        for name, seq, qual in islice(_records(fh), max_reads):
            first_name = first_name or name
            lengths.append(len(seq))
            codes = np.frombuffer(qual.encode(), dtype=np.uint8)
            if codes.size:
                min_q = min(min_q, int(codes.min()))
                q = codes.astype(np.int16) - 33
                mean_q.append(float(q.mean()))
                q30 += int((q >= 30).sum())
            s = seq.upper()
            gc += s.count("G") + s.count("C")
            n_n += s.count("N")
            n_bases += len(s)
    if not lengths:
        lines.append("reads: none")
        return "\n".join(lines)
    if len(lengths) < ctx.numeric_minimum:
        lines.append(f"reads sampled: {len(lengths)} (first reads of the file)")
        lines.append("  " + WITHHELD)
        return "\n".join(lines)
    encoding = "Phred+33" if min_q < 59 else "Phred+64 or Phred+33 without low qualities"
    mate = ("read 1" if first_name.split(" ")[-1].startswith("1:") or first_name.rstrip().endswith("/1")
            else "read 2" if first_name.split(" ")[-1].startswith("2:") or first_name.rstrip().endswith("/2")
            else "not indicated")
    lines += [
        f"reads sampled: {len(lengths)} (first reads of the file; use options {{\"full\": \"true\"}} to count all)",
        "  " + mean_line(ctx, "read length", lengths) + f"; distinct lengths={len(set(lengths))}",
        "  " + mean_line(ctx, "mean base quality per read (Phred+33)", mean_q),
        f"  bases with quality >= 30: {frac(q30, n_bases)}; GC: {frac(gc, n_bases)}; N: {frac(n_n, n_bases)}",
        f"  quality encoding: {encoding}; mate in read names: {mate}",
    ]
    return "\n".join(lines)


register(Format(
    name="fastq",
    description="FASTQ (.fastq/.fq, optionally compressed): sampled read length, base quality, GC and N content "
                "(read names never shown); full=true counts all reads and bases.",
    match=match,
    describe=describe,
    options={
        "max_reads": "reads to sample from the start (default 100000, max 2000000)",
        "full": "true to count every read and base (slow for large files)",
    },
    priority=10,
))
