"""Regenerate the dummy genetics fixtures in this folder (needs numpy, pysam, Pgenlib).

    python tests/data/genetics/make_fixtures.py

All data is synthetic. Sample IDs GTX-0001..GTX-0012 are in tests/data/dummy_sample_ids.txt.
"""

from __future__ import annotations

import gzip
import math
import os
from pathlib import Path

import numpy as np
import pgenlib
import pysam

HERE = Path(__file__).resolve().parent
RNG = np.random.default_rng(7)
SAMPLES = [f"GTX-{i:04d}" for i in range(1, 13)]
N_S = len(SAMPLES)


def variants():
    """200 variants on 1, 2, X with one indel, one duplicated position, one missing ID."""
    out = []
    for i in range(200):
        chrom = "1" if i < 100 else "2" if i < 170 else "X"
        pos = 1000 + 37 * i
        ref, alt = RNG.choice(list("ACGT"), 2, replace=False)
        out.append([chrom, f"rs{1000 + i}", pos, str(ref), str(alt)])
    out[5][3], out[5][4] = "A", "AT"          # indel
    out[7][2] = out[6][2]                       # duplicated position
    out[9][1] = "."                             # missing ID
    return out


def genotypes(n_var: int) -> np.ndarray:
    """ALT counts 0/1/2, -9 missing; variant 0 monomorphic, a few missing calls."""
    af = RNG.uniform(0.02, 0.5, n_var)
    g = RNG.binomial(2, af[:, None], (n_var, N_S)).astype(np.int8)
    g[0] = 0
    g[RNG.random((n_var, N_S)) < 0.02] = -9
    return g


def write_plink1(var, g):
    with open(HERE / "geno.fam", "w") as f:
        for i, s in enumerate(SAMPLES):
            sex = [1, 2, 0][i % 3] if i < 11 else 2
            pheno = [1, 2, -9][i % 3]
            pat, mat = ("GTX-0001", "GTX-0002") if s == "GTX-0003" else ("0", "0")
            f.write(f"FAM{1 + i // 4}\t{s}\t{pat}\t{mat}\t{sex}\t{pheno}\n")
    with open(HERE / "geno.bim", "w") as f:
        for chrom, vid, pos, ref, alt in var:
            f.write(f"{chrom}\t{vid}\t0\t{pos}\t{alt}\t{ref}\n")   # A1 = ALT, A2 = REF
    code = {2: 0b00, -9: 0b01, 1: 0b10, 0: 0b11}            # A1 (=ALT) count -> 2-bit code
    per_var = math.ceil(N_S / 4)
    with open(HERE / "geno.bed", "wb") as f:
        f.write(b"\x6c\x1b\x01")
        for row in g:
            buf = bytearray(per_var)
            for s, v in enumerate(row):
                buf[s // 4] |= code[int(v)] << (2 * (s % 4))
            f.write(bytes(buf))


def write_plink2(var, g):
    with open(HERE / "geno2.psam", "w") as f:
        f.write("#FID\tIID\tSEX\tbatch\n")
        for i, s in enumerate(SAMPLES):
            f.write(f"FAM{1 + i // 4}\t{s}\t{[1, 2][i % 2]}\tb{1 + i % 3}\n")
    with open(HERE / "geno2.pvar", "w") as f:
        f.write("##fileformat=PVARv1.0\n#CHROM\tPOS\tID\tREF\tALT\n")
        for chrom, vid, pos, ref, alt in var:
            f.write(f"{chrom}\t{pos}\t{vid}\t{ref}\t{alt}\n")
    with pgenlib.PgenWriter(bytes(str(HERE / "geno2.pgen"), "utf8"), N_S, len(var), False) as w:
        for row in g:
            w.append_biallelic(row.astype(np.int8))


def write_vcf(var, g):
    header = [
        "##fileformat=VCFv4.2",
        "##reference=file:///data/ref/GRCh38.fa",
        "##contig=<ID=1,length=249250621>", "##contig=<ID=2,length=243199373>", "##contig=<ID=X,length=155270560>",
        '##FILTER=<ID=PASS,Description="All filters passed">',
        '##FILTER=<ID=LowQual,Description="Low quality">',
        '##INFO=<ID=DP,Number=1,Type=Integer,Description="Depth">',
        '##FORMAT=<ID=GT,Number=1,Type=String,Description="Genotype">',
        '##FORMAT=<ID=DP,Number=1,Type=Integer,Description="Depth">',
        "#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\t" + "\t".join(SAMPLES),
    ]
    gt = {0: "0/0", 1: "0/1", 2: "1/1", -9: "./."}
    rows = []
    for i, ((chrom, vid, pos, ref, alt), row) in enumerate(zip(var, g)):
        if i == 7:
            continue                                # VCF positions must not repeat for this simple fixture
        alts = alt if i != 11 else f"{alt},{'G' if 'G' not in (ref, alt) else 'C'}"   # one multiallelic
        filt = "LowQual" if i % 10 == 3 else "PASS"
        qual = "." if i % 25 == 4 else f"{30 + i % 70}"
        calls = "\t".join(f"{gt[int(v)]}:{10 + (i + s) % 20}" for s, v in enumerate(row))
        rows.append(f"{chrom}\t{pos}\t{vid}\t{ref}\t{alts}\t{qual}\t{filt}\tDP={100 + i}\tGT:DP\t{calls}")
    text = "\n".join(header + rows) + "\n"
    (HERE / "calls_noindex.vcf").write_text(text)
    plain = HERE / "calls.vcf"
    plain.write_text(text)
    pysam.tabix_index(str(plain), preset="vcf", force=True)   # writes calls.vcf.gz + .tbi, removes calls.vcf


def write_reference():
    seqs = {"chr1": "".join(RNG.choice(list("ACGT"), 6000)), "chr2": "".join(RNG.choice(list("ACGT"), 4000))}
    with open(HERE / "ref.fa", "w") as f:
        for name, s in seqs.items():
            f.write(f">{name}\n" + "\n".join(s[i:i + 60] for i in range(0, len(s), 60)) + "\n")
    pysam.faidx(str(HERE / "ref.fa"))
    return seqs


def write_alignments(seqs):
    header = {
        "HD": {"VN": "1.6", "SO": "coordinate"},
        "SQ": [{"SN": n, "LN": len(s)} for n, s in seqs.items()],
        "RG": [{"ID": "rg1", "SM": "GTX-0001", "LB": "lib1", "PL": "ILLUMINA"},
               {"ID": "rg2", "SM": "GTX-0001", "LB": "lib2", "PL": "ILLUMINA"}],
        "PG": [{"ID": "bwa", "PN": "bwa", "VN": "0.7.17",
                "CL": "bwa mem ref.fa /data/raw/GTX-0001_R1.fastq.gz /data/raw/GTX-0001_R2.fastq.gz"}],
    }
    reads = []
    names = list(seqs)
    for k in range(200):
        tid = 0 if k < 130 else 1
        seq_ref = seqs[names[tid]]
        pos1 = int(RNG.integers(0, len(seq_ref) - 400))
        insert = int(RNG.integers(250, 350))
        pos2 = pos1 + insert - 100
        for mate, pos in ((1, pos1), (2, pos2)):
            a = pysam.AlignedSegment()
            a.query_name = f"read{k}"
            a.query_sequence = seq_ref[pos:pos + 100]
            a.flag = 0x1 | 0x2 | (0x40 if mate == 1 else 0x80) | (0x10 if mate == 2 else 0x20)
            if k % 20 == 0:
                a.flag |= 0x400                       # duplicate
            a.reference_id = tid
            a.reference_start = pos
            a.mapping_quality = 0 if k % 15 == 0 else 60
            a.cigarstring = "100M"
            a.next_reference_id = tid
            a.next_reference_start = pos2 if mate == 1 else pos1
            a.template_length = insert if mate == 1 else -insert
            a.query_qualities = pysam.qualitystring_to_array("".join(chr(33 + int(q)) for q in RNG.integers(20, 41, 100)))
            a.set_tag("RG", "rg1" if k % 2 else "rg2")
            reads.append(a)
    reads.sort(key=lambda r: (r.reference_id, r.reference_start))
    unsorted = HERE / "reads.unsorted.bam"
    with pysam.AlignmentFile(str(unsorted), "wb", header=header) as out:
        for r in reads:
            out.write(r)
        for k in range(10):                          # unmapped, no coordinate
            a = pysam.AlignedSegment()
            a.query_name = f"unmapped{k}"
            a.query_sequence = "A" * 100
            a.flag = 0x4
            a.query_qualities = pysam.qualitystring_to_array("I" * 100)
            out.write(a)
    # --no-PG and relative paths (run from this folder): no samtools command line, and no path of the
    # machine that made the fixtures, in the BAM/CRAM headers. htslib writes ref.fa's absolute path into the
    # CRAM's @SQ UR tags, so the CRAM is reheadered with UR:ref.fa (M5 checksums kept).
    cwd = os.getcwd()
    os.chdir(HERE)
    try:
        pysam.sort("--no-PG", "-o", "reads.bam", unsorted.name)
        unsorted.unlink()
        pysam.index("reads.bam")
        pysam.view("--no-PG", "-C", "-T", "ref.fa", "-o", "reads.cram", "reads.bam", catch_stdout=False)
        with pysam.AlignmentFile("reads.cram", reference_filename="ref.fa") as f:
            h = f.header.to_dict()
        for sq in h["SQ"]:
            sq["UR"] = "ref.fa"
        Path("header.sam").write_text(str(pysam.AlignmentHeader.from_dict(h)))
        pysam.reheader("--no-PG", "-i", "header.sam", "reads.cram", catch_stdout=False)
        Path("header.sam").unlink()
        pysam.index("reads.cram")
    finally:
        os.chdir(cwd)


def write_fastq():
    with gzip.open(HERE / "reads_R1.fastq.gz", "wt") as f:
        for k in range(500):
            n = 151 if k % 10 else 120
            seq = "".join(RNG.choice(list("ACGTN"), n, p=[0.29, 0.21, 0.21, 0.289, 0.001]))
            qual = "".join(chr(33 + int(q)) for q in RNG.integers(2, 41, n))
            f.write(f"@A00123:8:H7KJWDSXX:1:1101:{1000 + k}:1000 1:N:0:ACGTACGT\n{seq}\n+\n{qual}\n")


def write_bed():
    lines = ["track name=peaks description=dummy"]
    for k in range(40):
        chrom = "chr1" if k < 25 else "chr2"
        start = 1000 * k
        lines.append(f"{chrom}\t{start}\t{start + 200 + 10 * k}\tpeak{k}\t{k * 10}\t{'+-'[k % 2]}")
    (HERE / "peaks.bed").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    var = variants()
    g = genotypes(len(var))
    write_plink1(var, g)
    write_plink2(var, g)
    write_vcf(var, g)
    write_alignments(write_reference())
    write_fastq()
    write_bed()
    print("fixtures written to", HERE)
