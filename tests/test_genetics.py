"""Genetics handlers: PLINK 1/2, VCF, BAM/CRAM, FASTQ, BED. Fixtures: tests/data/genetics (make_fixtures.py)."""

import gzip
import shutil
from pathlib import Path

import pytest

import formats
import server
from airlock_core.guard import IdGuard

DATA = Path(__file__).resolve().parent / "data"
GEN = DATA / "genetics"


@pytest.fixture
def srv(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "DATA_ROOT", DATA)
    monkeypatch.setattr(server, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(server.CTX, "guard", IdGuard(DATA / "dummy_sample_ids.txt"))
    monkeypatch.delenv("CRAM_REFERENCE", raising=False)
    return server


@pytest.fixture
def tmp_srv(srv, monkeypatch, tmp_path):
    """Server rooted at a scratch copy of the genetics fixtures, for tests that modify files."""
    root = tmp_path / "data"
    shutil.copytree(GEN, root / "genetics")
    monkeypatch.setattr(server, "DATA_ROOT", root)
    return root / "genetics"


def ok(out: str) -> str:
    assert not out.startswith("Error"), out
    assert "GTX" not in out, out  # sample IDs never appear (they are in .fam/.psam/VCF/RG/@PG)
    return out


@pytest.mark.parametrize("name, fmt", [
    ("geno.bed", "plink"), ("geno.bim", "plink"), ("geno.fam", "plink"),
    ("geno2.pgen", "plink2"), ("geno2.pvar", "plink2"), ("geno2.psam", "plink2"),
    ("calls.vcf.gz", "vcf"), ("calls_noindex.vcf", "vcf"),
    ("reads.bam", "alignment"), ("reads.cram", "alignment"),
    ("reads_R1.fastq.gz", "fastq"), ("peaks.bed", "table"),
])
def test_detection(name, fmt):
    assert formats.detect(GEN / name).name == fmt


# ---------------------------------------------------------------- PLINK 1
def test_plink1_overview(srv):
    out = ok(srv.describe_file("genetics/geno.bed"))
    assert "samples (.fam): 12 in 3 families" in out
    assert "sex: female=5, male=<5, unknown=<5" in out
    assert "by chromosome: 1=100, 2=70, X=30" in out
    assert "variant IDs: missing=1 duplicated=0; duplicated positions=1" in out
    assert "genotypes (all variants × 12 samples)" in out
    assert "withheld" in out and "monomorphic=" not in out


def test_plink1_any_member_describes_the_set(srv):
    outs = {srv.describe_file(f"genetics/geno{ext}") for ext in (".bed", ".bim", ".fam")}
    assert len(outs) == 1


def test_plink1_max_variants(srv):
    assert "50 evenly spaced of 200 variants" in ok(srv.describe_file("genetics/geno.bed", {"max_variants": "50"}))
    assert srv.describe_file("genetics/geno.bed", {"max_variants": "0"}).startswith("Error: Option max_variants")


def test_plink1_value_counts(srv):
    assert ok(srv.value_counts("genetics/geno.fam", "SEX")).startswith("SEX: 12 rows total, 3 categories")
    assert ok(srv.value_counts("genetics/geno.bim", "CHR", options={"part": "variants"})).startswith("CHR: 200 rows")
    for col in ("IID", "FID", "PAT", "MAT"):
        assert srv.value_counts("genetics/geno.fam", col).startswith("Error: No such column")


def test_plink1_size_mismatch_and_missing_files(tmp_srv, srv):
    bed = tmp_srv / "geno.bed"
    bed.write_bytes(bed.read_bytes()[:-1])
    assert "does not match .bim/.fam" in ok(srv.describe_file("genetics/geno.bim"))
    bed.unlink()
    out = ok(srv.describe_file("genetics/geno.bim"))
    assert "(missing: .bed)" in out and "genotypes" not in out


# ---------------------------------------------------------------- PLINK 2
def test_plink2_matches_plink1_genotypes(srv):
    p1 = srv.describe_file("genetics/geno.bed").split("genotypes", 1)[1].replace("A1 allele", "ALT allele")
    p2 = ok(srv.describe_file("genetics/geno2.pgen")).split("genotypes", 1)[1]
    assert p1 == p2


def test_plink2_samples_part_hides_ids(srv):
    out = ok(srv.describe_file("genetics/geno2.psam", {"part": "samples"}))
    assert "- IID: ID column (values hidden)" in out and "- batch: string" in out
    assert ok(srv.value_counts("genetics/geno2.psam", "batch")).startswith("batch: 12 rows total, 3 categories")
    assert srv.value_counts("genetics/geno2.psam", "IID").startswith("Error: No such column")


def test_plink2_zstd_pvar(tmp_srv, srv):
    import zstandard
    pvar = tmp_srv / "geno2.pvar"
    (tmp_srv / "geno2.pvar.zst").write_bytes(zstandard.ZstdCompressor().compress(pvar.read_bytes()))
    pvar.unlink()
    out = ok(srv.describe_file("genetics/geno2.pvar.zst"))
    assert "variants (.pvar): 200" in out and "genotypes (all variants" in out


# ---------------------------------------------------------------- VCF
def test_vcf_indexed(srv):
    out = ok(srv.describe_file("genetics/calls.vcf.gz"))
    assert "VCF (VCFv4.2), 12 samples, 3 contigs in header, indexed" in out
    assert "reference: GRCh38.fa" in out
    assert "by type: indel=1, multiallelic=1, SNV=197" in out
    assert "FILTER: LowQual=20, PASS=179" in out
    assert "genotypes (all sampled variants × 12 samples)" in out


def test_vcf_without_index_and_full_count(srv):
    assert "first records of the file" in ok(srv.describe_file("genetics/calls_noindex.vcf"))
    out = ok(srv.describe_file("genetics/calls.vcf.gz", {"full": "true"}))
    assert "records (all): 199" in out and "by chromosome: 1=99, 2=70, X=30" in out


def test_vcf_sites_only(tmp_srv, srv):
    lines = (tmp_srv / "calls_noindex.vcf").read_text().splitlines()
    sites = [l if l.startswith("##") else "\t".join(l.split("\t")[:8]) for l in lines]
    (tmp_srv / "sites.vcf").write_text("\n".join(sites) + "\n")
    out = ok(srv.describe_file("genetics/sites.vcf"))
    assert "0 samples" in out and "genotypes: none (sites-only VCF)" in out


def test_vcf_unreadable(tmp_srv, srv):
    (tmp_srv / "broken.vcf.gz").write_bytes(b"not a vcf")
    assert srv.describe_file("genetics/broken.vcf.gz").startswith("Error")


# ---------------------------------------------------------------- BAM / CRAM
def test_bam(srv):
    out = ok(srv.describe_file("genetics/reads.bam"))  # RG SM and @PG CL contain GTX-0001
    assert "read groups: 2; distinct samples (SM)=1, libraries (LB)=2" in out
    assert "programs (@PG, command lines not shown): bwa 0.7.17=1" in out
    assert "index: mapped=400 unmapped=10" in out
    assert "duplicate=0.05" in out
    assert "insert size (proper pairs, |TLEN|): mean=297" in out
    assert "mean base quality per read" in out
    assert "(10 kb)" in out


def test_cram_without_reference(srv):
    out = ok(srv.describe_file("genetics/reads.cram"))
    assert "decoded without reference" in out
    assert "read length: mean=100 " in out  # unmapped reads (no CIGAR) are skipped
    assert "mean base quality" not in out


def test_cram_with_reference(srv, monkeypatch):
    monkeypatch.setenv("CRAM_REFERENCE", str(GEN / "ref.fa"))
    out = ok(srv.describe_file("genetics/reads.cram"))
    assert "decoded without reference" not in out
    assert "mean base quality per read" in out


# ---------------------------------------------------------------- FASTQ
def test_fastq(srv):
    out = ok(srv.describe_file("genetics/reads_R1.fastq.gz"))
    assert "reads sampled: 500" in out
    assert "distinct lengths=2" in out
    assert "quality encoding: Phred+33; mate in read names: read 1" in out
    assert "A00123" not in out and "H7KJWDSXX" not in out  # read names never shown


def test_fastq_full_and_max_reads(srv):
    assert "reads (all): 500, bases: 73950" in ok(srv.describe_file("genetics/reads_R1.fastq.gz", {"full": "true"}))
    assert "reads sampled: 10 " in ok(srv.describe_file("genetics/reads_R1.fastq.gz", {"max_reads": "10"}))


def test_not_a_fastq(tmp_srv, srv):
    with gzip.open(tmp_srv / "bad.fastq.gz", "wt") as f:
        f.write("hello\nworld\n")
    assert srv.describe_file("genetics/bad.fastq.gz").startswith("Error: This does not look like a FASTQ")


# ---------------------------------------------------------------- BED
def test_plain_bed_gets_column_names_and_length(srv):
    out = ok(srv.describe_file("genetics/peaks.bed"))
    assert out.startswith("peaks.bed: 40 rows × 7 columns")
    assert "- chrom: string" in out and "- length: numeric missing=0 unique=40 withheld" in out
    assert ok(srv.value_counts("genetics/peaks.bed", "chrom")).startswith("chrom: 40 rows total, 2 categories")


def test_tensorqtl_bed_header_and_sample_columns(tmp_srv, srv):
    (tmp_srv / "pheno.bed").write_text(
        "#chr\tstart\tend\tphenotype_id\tGTX-0001\tGTX-0002\tGTX-0003\n"
        "chr1\t100\t101\tENSG1\t0.1\t0.2\t0.3\nchr1\t200\t201\tENSG2\t1.1\t1.2\t1.3\n")
    out = ok(srv.describe_file("genetics/pheno.bed"))
    assert "[3 sample columns (column names are sample IDs)]" in out
    assert "- chr: string" in out
