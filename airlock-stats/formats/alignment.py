"""BAM / CRAM / SAM alignments, read with pysam.

Header: read groups are counted (SM/LB values are never shown, only how many distinct),
programs are listed by name and version only (@PG CL command lines can contain paths
with sample IDs). With a BAM index, mapped/unmapped totals come from the index.
Reads are sampled: with an index, spread over the largest contigs; without, from the start.

CRAM: set CRAM_REFERENCE to the reference FASTA (on the real-data side). Without it,
reads are decoded without sequence and base qualities, so read length comes from CIGAR.
"""

from __future__ import annotations

import os
from collections import Counter
from pathlib import Path

from common import WITHHELD, Context
from formats import Format, base_suffix, register
from formats._genostats import counts_line, frac, int_option, mean_line
from airlock_core.guard import UserError

# htslib required_fields: everything except SEQ (0x200), QUAL (0x400) and AUX (0x800).
CRAM_NO_SEQ = b"required_fields=0x1FF"
FLAGS = [("paired", 0x1), ("proper pair", 0x2), ("unmapped", 0x4), ("secondary", 0x100),
         ("QC fail", 0x200), ("duplicate", 0x400), ("supplementary", 0x800)]


def match(p: Path) -> bool:
    return base_suffix(p) in (".bam", ".cram", ".sam")


def _open(p: Path):
    import pysam
    kind = base_suffix(p)
    kw = {}
    if kind == ".cram":
        ref = os.environ.get("CRAM_REFERENCE")
        if ref and Path(ref).is_file():
            kw["reference_filename"] = ref
        else:
            kw["format_options"] = [CRAM_NO_SEQ]
    mode = {".bam": "rb", ".cram": "rc", ".sam": "r"}[kind]
    try:
        return pysam.AlignmentFile(str(p), mode, check_sq=False, **kw), "reference_filename" in kw
    except (OSError, ValueError):
        raise UserError("Could not open this file as BAM/CRAM/SAM.") from None


def _bp(n: int) -> str:
    for unit, size in (("Gb", 1e9), ("Mb", 1e6), ("kb", 1e3)):
        if n >= size:
            return f"{n / size:.3g} {unit}"
    return f"{n} bp"


def _header_lines(af, ctx: Context) -> list[str]:
    h = af.header.to_dict()
    hd = h.get("HD", {})
    sq = h.get("SQ", [])
    rg = h.get("RG", [])
    pg = h.get("PG", [])
    lines = [
        f"header: sort order={hd.get('SO', 'unknown')}, {len(sq)} reference sequences"
        + (f" ({_bp(sum(s.get('LN', 0) for s in sq))})" if sq else ""),
        f"  read groups: {len(rg)}; distinct samples (SM)={len({r.get('SM') for r in rg if r.get('SM')})}, "
        f"libraries (LB)={len({r.get('LB') for r in rg if r.get('LB')})}",
        "  " + counts_line("platforms (PL)", Counter(str(r.get("PL", "unknown")) for r in rg)),
    ]
    progs = Counter(f"{ctx.guard.mask(str(g.get('PN', g.get('ID', '?'))))} {ctx.guard.mask(str(g.get('VN', '')))}".strip()
                    for g in pg)
    lines.append("  " + counts_line("programs (@PG, command lines not shown)", progs))
    return lines


def _index_lines(af) -> tuple[list[str], list[str]]:
    """Totals from a BAM index, and the contigs ordered by mapped reads."""
    try:
        stats = af.get_index_statistics()
    except (ValueError, AttributeError):
        return [], []
    mapped = sum(s.mapped for s in stats)
    unmapped = sum(s.unmapped for s in stats) + af.nocoordinate
    top = sorted(stats, key=lambda s: -s.mapped)
    return ([f"index: mapped={mapped} unmapped={unmapped} ({frac(unmapped, mapped + unmapped)} unmapped)",
             "  " + counts_line("mapped by contig", {s.contig: s.mapped for s in top if s.mapped}, limit=25)],
            [s.contig for s in top if s.mapped])


def _sample_reads(af, contigs: list[str], n: int):
    if not contigs:
        out = []
        for read in af.fetch(until_eof=True):
            out.append(read)
            if len(out) >= n:
                break
        return out, "first reads of the file"
    contigs = contigs[:24]
    quota = max(1, n // len(contigs))
    out = []
    for c in contigs:
        for k, read in enumerate(af.fetch(c)):
            if k >= quota:
                break
            out.append(read)
    return out, (f"up to {quota} reads from the start of each of the {len(contigs)} contigs with most reads; "
                 "mapped reads only, see the index line for unmapped")


def describe(p: Path, ctx: Context, opts: dict) -> str:
    af, with_ref = _open(p)
    with af:
        kind = base_suffix(p)[1:].upper()
        lines = [f"{ctx.guard.mask(p.name)}: {kind}"
                 + (" (decoded without reference: no sequence or base qualities)" if kind == "CRAM" and not with_ref else "")]
        lines += _header_lines(af, ctx)
        idx_lines, contigs = _index_lines(af) if kind == "BAM" and af.has_index() else ([], [])
        lines += idx_lines
        reads, how = _sample_reads(af, contigs, int_option(opts, "max_reads", 100000, 2000000))
        lines.append(f"reads sampled: {len(reads)} ({how})")
        if not reads:
            return "\n".join(lines)
        n = len(reads)
        if n < ctx.numeric_minimum:
            lines.append("  " + WITHHELD)
            return "\n".join(lines)
        lines.append("  flags: " + ", ".join(f"{name}={frac(sum(bool(r.flag & bit) for r in reads), n)}"
                                             for name, bit in FLAGS))
        primary = [r for r in reads if not (r.is_secondary or r.is_supplementary)]
        mapped = [r for r in primary if not r.is_unmapped]
        mq = [r.mapping_quality for r in mapped]
        lines += [
            "  " + mean_line(ctx, "MAPQ (mapped primary)", mq)
            + (f"; MAPQ>=30: {frac(sum(q >= 30 for q in mq), len(mq))}, MAPQ=0: {frac(sum(q == 0 for q in mq), len(mq))}"
               if len(mq) >= ctx.numeric_minimum else ""),
            "  " + mean_line(ctx, "read length", [n for r in primary if (n := r.query_length or r.infer_read_length())]),
            "  " + mean_line(ctx, "insert size (proper pairs, |TLEN|)",
                             [abs(r.template_length) for r in mapped if r.is_proper_pair and r.is_read1 and r.template_length]),
        ]
        if with_ref or kind != "CRAM":
            quals = [sum(q) / len(q) for r in primary[:20000] if (q := r.query_qualities) is not None and len(q)]
            if quals:
                lines.append("  " + mean_line(ctx, "mean base quality per read", quals))
    return "\n".join(lines)


register(Format(
    name="alignment",
    description="BAM/CRAM/SAM: header (read groups counted, sample names never shown), index totals for BAM, "
                "and sampled read flags, MAPQ, read length, insert size and base quality. "
                "CRAM uses the CRAM_REFERENCE FASTA if set.",
    match=match,
    describe=describe,
    options={"max_reads": "reads to sample (default 100000, max 2000000)"},
    priority=10,
))
