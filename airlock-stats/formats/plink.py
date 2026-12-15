"""PLINK 1 binary filesets (.bed + .bim + .fam). Any of the three files describes the whole set.

Genotypes are decoded with numpy from evenly spaced variants (option max_variants), so large
files are summarized without reading everything. Only distributions are reported.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from common import Context, check_size, contributor_ids, numeric_summary, small
from formats import Format, register
from formats._genostats import (counts_line, evenly_spaced, genotype_lines, int_option, sampled_variants,
                                variant_table_lines)
from airlock_core.guard import UserError

MAGIC = b"\x6c\x1b"
FAM_COLUMNS = ["FID", "IID", "PAT", "MAT", "SEX", "PHENO"]
BIM_COLUMNS = ["CHR", "ID", "CM", "POS", "A1", "A2"]
ID_COLUMNS = {"FID", "IID", "PAT", "MAT"}
# Two-bit codes (SNP-major) -> count of A1 alleles; 0b01 is missing.
DECODE = np.array([2.0, np.nan, 1.0, 0.0])


def _is_plink_bed(p: Path) -> bool:
    with open(p, "rb") as f:
        return f.read(2) == MAGIC


def match(p: Path) -> bool:
    ext = p.suffix.lower()
    return ext in (".bim", ".fam") or (ext == ".bed" and _is_plink_bed(p))


def _files(p: Path) -> dict[str, Path]:
    prefix = p.with_suffix("")
    return {ext: prefix.with_suffix(ext) for ext in (".bed", ".bim", ".fam")}


def _read_fam(f: Path) -> pd.DataFrame:
    df = pd.read_csv(f, sep=r"\s+", header=None, dtype=str)
    if df.shape[1] < 6:
        raise UserError(".fam must have 6 columns (FID IID PAT MAT SEX PHENO).")
    return df.iloc[:, :6].set_axis(FAM_COLUMNS, axis=1)


def _read_bim(f: Path) -> pd.DataFrame:
    df = pd.read_csv(f, sep=r"\s+", header=None, dtype={0: str, 1: str, 4: str, 5: str})
    if df.shape[1] < 6:
        raise UserError(".bim must have 6 columns (CHR ID CM POS A1 A2).")
    return df.iloc[:, :6].set_axis(BIM_COLUMNS, axis=1)


def _sample_lines(fam: pd.DataFrame, ctx: Context) -> list[str]:
    sex = Counter({"1": "male", "2": "female"}.get(s, "unknown") for s in fam["SEX"])
    pheno = fam["PHENO"]
    if pheno.isin(["1", "2", "0", "-9"]).all():
        ph = counts_line("phenotype", Counter({"1": "control", "2": "case"}.get(v, "missing") for v in pheno), ctx)
    else:
        values = pd.to_numeric(pheno.replace({"-9": None}), errors="coerce")
        ids = contributor_ids(fam["IID"])
        ph = f"phenotype (quantitative): {numeric_summary(values, ctx, contributors=(ids,))}"
    founders = int(((fam["PAT"] == "0") & (fam["MAT"] == "0")).sum())
    return [
        f"samples (.fam): {len(fam)} in {fam['FID'].nunique()} families; founders={small(founders, ctx)}, "
        f"with parents={small(len(fam) - founders, ctx)}; duplicated FID+IID={int(fam.duplicated(['FID', 'IID']).sum())}",
        "  " + counts_line("sex", sex, ctx),
        "  " + ph,
    ]


def _read_genotypes(bed: Path, n_samp: int, n_var: int, idx: np.ndarray) -> np.ndarray:
    per_var = math.ceil(n_samp / 4)
    out = np.empty((len(idx), n_samp))
    with open(bed, "rb") as f:
        head = f.read(3)
        if head[:2] != MAGIC or head[2] != 1:
            raise UserError("Only SNP-major PLINK .bed files are supported.")
        for row, i in enumerate(idx):
            f.seek(3 + int(i) * per_var)
            raw = np.frombuffer(f.read(per_var), dtype=np.uint8)
            codes = (raw[:, None] >> np.array([0, 2, 4, 6], dtype=np.uint8)) & 3
            out[row] = DECODE[codes.reshape(-1)[:n_samp]]
    return out


def describe(p: Path, ctx: Context, opts: dict) -> str:
    files = _files(p)
    missing = [ext for ext, f in files.items() if not f.is_file()]
    lines = [f"{ctx.guard.mask(files['.bed'].stem)}: PLINK 1 binary fileset"
             + (f" (missing: {', '.join(missing)})" if missing else "")]
    fam = bim = None
    if ".fam" not in missing:
        check_size(files[".fam"], ctx)
        fam = _read_fam(files[".fam"])
        lines += _sample_lines(fam, ctx)
    if ".bim" not in missing:
        check_size(files[".bim"], ctx)
        bim = _read_bim(files[".bim"])
        lines.append(f"variants (.bim): {len(bim)}")
        lines += ["  " + l for l in variant_table_lines(bim["CHR"], bim["POS"], bim["ID"], bim["A2"], bim["A1"])]
    if fam is not None and bim is not None and ".bed" not in missing:
        expected = 3 + len(bim) * math.ceil(len(fam) / 4)
        actual = files[".bed"].stat().st_size
        if actual != expected:
            lines.append(f"genotypes (.bed): size {actual} bytes does not match .bim/.fam (expected {expected}); not read")
        else:
            idx = evenly_spaced(len(bim), int_option(opts, "max_variants", 20000, 200000))
            g = _read_genotypes(files[".bed"], len(fam), len(bim), idx)
            lines += genotype_lines(g, sampled_variants(len(idx), len(bim)), ctx, fam["IID"], allele="A1")
    return "\n".join(lines)


def load_table(p: Path, ctx: Context, opts: dict) -> pd.DataFrame:
    files = _files(p)
    part = opts.get("part", "samples")
    if part == "samples":
        check_size(files[".fam"], ctx)
        return _read_fam(files[".fam"]).drop(columns=list(ID_COLUMNS))
    if part == "variants":
        check_size(files[".bim"], ctx)
        return _read_bim(files[".bim"])
    raise UserError("Option part must be samples (.fam) or variants (.bim).")


register(Format(
    name="plink",
    description="PLINK 1 binary fileset (.bed/.bim/.fam; any of the three describes the set): samples, "
                "variants by chromosome and type, and genotype call rate / allele frequency / heterozygosity distributions.",
    match=match,
    describe=describe,
    load_table=load_table,
    options={
        "max_variants": "evenly spaced variants to decode for genotype summaries (default 20000, max 200000)",
        "part": "for value_counts: samples (.fam, ID columns removed; default) or variants (.bim)",
    },
    priority=10,
))
