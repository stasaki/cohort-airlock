"""PLINK 2 binary filesets (.pgen + .pvar[.zst] + .psam). Any of the three describes the set.

.psam and .pvar are text; genotypes are read from evenly spaced variants with pgenlib
(the PLINK 2 authors' reader). Only distributions are reported.
"""

from __future__ import annotations

import dataclasses
import io
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from common import Context, check_size, describe_dataframe
from formats import Format, register
from formats._genostats import (counts_line, evenly_spaced, genotype_lines, int_option, sampled_variants,
                                variant_table_lines)
from airlock_core.guard import UserError

ID_COLUMNS = frozenset({"fid", "iid", "pat", "mat", "sid"})
BIM_STYLE = ["CHROM", "ID", "CM", "POS", "ALT", "REF"]


def match(p: Path) -> bool:
    name = p.name.lower()
    return name.endswith((".pgen", ".psam", ".pvar", ".pvar.zst"))


def _files(p: Path) -> dict[str, Path]:
    name = p.name
    for ext in (".pvar.zst", ".pgen", ".psam", ".pvar"):
        if name.lower().endswith(ext):
            prefix = p.with_name(name[: -len(ext)])
            break
    pvar = prefix.with_name(prefix.name + ".pvar")
    if not pvar.is_file() and prefix.with_name(prefix.name + ".pvar.zst").is_file():
        pvar = prefix.with_name(prefix.name + ".pvar.zst")
    return {".pgen": prefix.with_name(prefix.name + ".pgen"), ".pvar": pvar,
            ".psam": prefix.with_name(prefix.name + ".psam")}


def _text(f: Path) -> str:
    if f.name.lower().endswith(".zst"):
        import zstandard
        with open(f, "rb") as fh:
            return zstandard.ZstdDecompressor().stream_reader(fh).read().decode()
    return f.read_text()


def _read_header_table(text: str, fallback: list[str] | None) -> pd.DataFrame:
    lines = [l for l in text.splitlines() if l and not l.startswith("##")]
    if lines and lines[0].startswith("#"):
        cols = lines[0][1:].split("\t")
        body = "\n".join(lines[1:])
        return pd.read_csv(io.StringIO(body), sep="\t", header=None, names=cols, dtype=str)
    if fallback is None:
        raise UserError("Header line (#FID/#IID ...) not found.")
    df = pd.read_csv(io.StringIO("\n".join(lines)), sep=r"\s+", header=None, dtype=str)
    return df.iloc[:, : len(fallback)].set_axis(fallback[: df.shape[1]], axis=1)


def _read_psam(f: Path) -> pd.DataFrame:
    df = _read_header_table(f.read_text(), fallback=["FID", "IID", "PAT", "MAT", "SEX", "PHENO1"])
    return df


def _read_pvar(f: Path) -> pd.DataFrame:
    df = _read_header_table(_text(f), fallback=BIM_STYLE)
    if not {"CHROM", "POS", "REF", "ALT"} <= set(df.columns):
        raise UserError(".pvar must have CHROM, POS, REF and ALT columns.")
    if "ID" not in df.columns:
        df["ID"] = "."
    return df


def _id_cols(df: pd.DataFrame) -> list:
    return [c for c in df.columns if str(c).lower() in ID_COLUMNS]


def describe(p: Path, ctx: Context, opts: dict) -> str:
    files = _files(p)
    missing = [ext for ext, f in files.items() if not f.is_file()]
    lines = [f"{ctx.guard.mask(files['.pgen'].stem)}: PLINK 2 binary fileset"
             + (f" (missing: {', '.join(missing)})" if missing else "")]
    psam = pvar = None
    if ".psam" not in missing:
        check_size(files[".psam"], ctx)
        psam = _read_psam(files[".psam"])
        if opts.get("part") == "samples":
            ctx2 = dataclasses.replace(ctx, id_columns=ctx.id_columns | ID_COLUMNS)
            return describe_dataframe(psam, ctx2, f"{lines[0]} [samples]")
        sex = Counter({"1": "male", "2": "female"}.get(str(s), "unknown") for s in psam.get("SEX", pd.Series([], dtype=str)))
        extra = [c for c in psam.columns if c not in _id_cols(psam) and c != "SEX"]
        lines.append(f"samples (.psam): {len(psam)}"
                     + (f" in {psam['FID'].nunique()} families" if "FID" in psam.columns else ""))
        if "SEX" in psam.columns:
            lines.append("  " + counts_line("sex", sex, ctx))
        lines.append(f"  other columns: {', '.join(map(str, extra)) if extra else 'none'}"
                     + ' (summarize with options {"part": "samples"})' * bool(extra))
    if ".pvar" not in missing:
        check_size(files[".pvar"], ctx)
        pvar = _read_pvar(files[".pvar"])
        lines.append(f"variants (.pvar): {len(pvar)}")
        lines += ["  " + l for l in variant_table_lines(pvar["CHROM"], pvar["POS"], pvar["ID"], pvar["REF"], pvar["ALT"])]
    if psam is not None and pvar is not None and ".pgen" not in missing:
        import pgenlib
        n_samp, n_var = len(psam), len(pvar)
        idx = evenly_spaced(n_var, int_option(opts, "max_variants", 20000, 200000))
        try:
            reader = pgenlib.PgenReader(bytes(str(files[".pgen"]), "utf8"), raw_sample_ct=n_samp)
        except Exception:
            lines.append("genotypes (.pgen): could not be opened (does it match .psam/.pvar?)")
        else:
            with reader:
                if reader.get_variant_ct() != n_var:
                    lines.append("genotypes (.pgen): variant count does not match .pvar; not read")
                else:
                    buf = np.empty(n_samp, dtype=np.int8)
                    g = np.empty((len(idx), n_samp))
                    for row, i in enumerate(idx):
                        reader.read(int(i), buf)
                        g[row] = np.where(buf < 0, np.nan, buf)
                    lines += genotype_lines(g, sampled_variants(len(idx), n_var), ctx,
                                            psam.get("IID", []), allele="ALT")
    return "\n".join(lines)


def load_table(p: Path, ctx: Context, opts: dict) -> pd.DataFrame:
    files = _files(p)
    part = opts.get("part", "samples")
    if part == "samples":
        check_size(files[".psam"], ctx)
        df = _read_psam(files[".psam"])
        return df.drop(columns=_id_cols(df))
    if part == "variants":
        check_size(files[".pvar"], ctx)
        return _read_pvar(files[".pvar"])
    raise UserError("Option part must be samples (.psam) or variants (.pvar).")


register(Format(
    name="plink2",
    description="PLINK 2 binary fileset (.pgen/.pvar[.zst]/.psam; any of the three describes the set): samples, "
                "variants by chromosome and type, and genotype call rate / allele frequency / heterozygosity distributions.",
    match=match,
    describe=describe,
    load_table=load_table,
    options={
        "max_variants": "evenly spaced variants to read for genotype summaries (default 20000, max 200000)",
        "part": "describe_file: samples summarizes all .psam columns (IDs hidden). "
                "value_counts: samples (.psam, ID columns removed; default) or variants (.pvar)",
    },
    priority=10,
))
