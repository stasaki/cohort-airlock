"""VCF / BCF (plain, bgzipped, indexed or not), read with pysam.

Sample names in the header are never shown, only their number. Records are sampled:
with an index, spread over the contigs; without one, from the start of the file.
Genotype summaries use a smaller subset because parsing every sample is slow.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import numpy as np

from common import Context
from formats import Format, base_suffix, register
from formats._genostats import bool_option, counts_line, frac, genotype_lines, int_option, mean_line, variant_type
from airlock_core.guard import UserError

FIELD_LIST_LIMIT = 40


def match(p: Path) -> bool:
    return base_suffix(p) in (".vcf", ".bcf")


def _has_index(p: Path) -> bool:
    return any(p.with_name(p.name + ext).is_file() for ext in (".tbi", ".csi"))


def _records(vf, indexed: bool, n: int):
    """Up to n records: spread over contigs if indexed, else from the start. Returns (records, how)."""
    if not indexed:
        out = []
        for rec in vf:
            out.append(rec)
            if len(out) >= n:
                break
        return out, "first records of the file"
    contigs = list(vf.header.contigs)
    quota = max(1, n // max(1, len(contigs)))
    out = []
    for c in contigs:
        try:
            for k, rec in enumerate(vf.fetch(c)):
                if k >= quota:
                    break
                out.append(rec)
        except ValueError:
            continue
    return out, f"up to {quota} records from the start of each contig"


def _dosages(recs, n_samples: int) -> np.ndarray:
    """ALT allele counts (0/1/2; NaN if missing) for diploid GTs; any non-REF allele counts as ALT."""
    g = np.full((len(recs), n_samples), np.nan)
    for r, rec in enumerate(recs):
        fields = str(rec).rstrip("\n").split("\t")
        keys = fields[8].split(":") if len(fields) > 8 else []
        if "GT" not in keys:
            continue
        gi = keys.index("GT")
        for s, sample in enumerate(fields[9:9 + n_samples]):
            parts = sample.split(":")
            gt = parts[gi] if gi < len(parts) else "."
            alleles = gt.replace("|", "/").split("/")
            if "." in alleles or len(alleles) != 2:
                continue
            g[r, s] = sum(a != "0" for a in alleles)
    return g


def describe(p: Path, ctx: Context, opts: dict) -> str:
    import pysam
    try:
        vf = pysam.VariantFile(str(p))
    except (OSError, ValueError):
        raise UserError("Could not open this file as VCF/BCF.") from None
    with vf:
        h = vf.header
        n_samples = len(h.samples)
        indexed = _has_index(p)
        contig_lengths = {c: h.contigs[c].length for c in h.contigs}
        ref = next((r.value for r in h.records if r.key == "reference"), None)
        lines = [
            f"{ctx.guard.mask(p.name)}: {'BCF' if base_suffix(p) == '.bcf' else 'VCF'}"
            f" ({h.version}), {n_samples} samples, {len(contig_lengths)} contigs in header, "
            f"{'indexed' if indexed else 'no index (.tbi/.csi)'}",
        ]
        if ref:
            lines.append(f"reference: {ctx.guard.mask(Path(str(ref)).name)}")
        for label, keys in (("INFO", list(h.info)), ("FORMAT", list(h.formats)), ("FILTER", list(h.filters))):
            more = f" … {len(keys) - FIELD_LIST_LIMIT} more" if len(keys) > FIELD_LIST_LIMIT else ""
            lines.append(f"{label} fields ({len(keys)}): {', '.join(keys[:FIELD_LIST_LIMIT])}{more}")

        if bool_option(opts, "full"):
            chrom, types, n = Counter(), Counter(), 0
            for rec in vf:
                n += 1
                chrom[rec.chrom] += 1
                types[variant_type(rec.ref or "", list(rec.alts or []))] += 1
            lines += [f"records (all): {n}", "  " + counts_line("by chromosome", chrom), "  " + counts_line("by type", types)]
            return "\n".join(lines)

        recs, how = _records(vf, indexed, int_option(opts, "max_records", 20000, 200000))
        lines.append(f"records sampled: {len(recs)} ({how}; "
                     'use options {"full": "true"} to count every record)')
        if not recs:
            return "\n".join(lines)
        filt = Counter()
        for rec in recs:
            keys = list(rec.filter.keys())
            filt.update(keys if keys else ["."])
        quals = [rec.qual for rec in recs if rec.qual is not None]
        lines += [
            "  " + counts_line("by chromosome", Counter(r.chrom for r in recs)),
            "  " + counts_line("by type", Counter(variant_type(r.ref or "", list(r.alts or [])) for r in recs)),
            "  " + counts_line("FILTER", filt),
            "  " + mean_line(ctx, "QUAL", quals) + f" (missing for {frac(len(recs) - len(quals), len(recs))})",
            f"  ID present: {frac(sum(r.id is not None for r in recs), len(recs))}",
        ]
        if n_samples:
            k = int_option(opts, "max_genotype_records", 2000, 20000)
            step = max(1, len(recs) // k)
            sub = recs[::step][:k]
            how = "all sampled" if len(sub) == len(recs) else f"{len(sub)} evenly spaced of the {len(recs)} sampled"
            lines += genotype_lines(_dosages(sub, n_samples), how, ctx, list(h.samples), allele="ALT (any non-REF)")
        else:
            lines.append("genotypes: none (sites-only VCF)")
    return "\n".join(lines)


register(Format(
    name="vcf",
    description="VCF/BCF (.vcf, .vcf.gz, .bcf; index used if present): header summary (sample count only), "
                "records by chromosome/type/FILTER/QUAL, and genotype call rate / allele frequency / heterozygosity distributions.",
    match=match,
    describe=describe,
    options={
        "max_records": "records to sample (default 20000, max 200000)",
        "max_genotype_records": "of those, records whose genotypes are parsed (default 2000, max 20000)",
        "full": "true to count every record by chromosome and type (slow for large files; no genotypes)",
    },
    priority=10,
))
