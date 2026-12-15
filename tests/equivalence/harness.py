"""Decisions of the disclosure-control code on a fixed set of inputs, for equivalence checks.

Runs one implementation (the modules on sys.path) on:
- every fixture under the given data roots, through every airlock-stats tool, the export, the inventory rules;
- the omics sidecar of each root's omics/dummy_expr.rds with the .rds changed in various ways (staleness);
- a generated set of edge cases (seeded, so the same every run): ID-like strings, short and long digit runs,
  numeric IDs with leading zeros, small cells, ages above 89, dates, geography, per-person tables, free text;
and returns {case: decision}. Decisions are the text a tool returns, or "ok" / "refused: <message>" for a rule check.

tests/test_equivalence.py compares the current code with the decisions recorded in tests/equivalence/. The
recording was checked against the code this repository started from (outside the repository): every decision was
identical or stricter, none looser.

Usage: python -I tests/equivalence/harness.py IMPL WORK_DIR OUT.json ROOT... --rules FILE... --path DIR...
       IMPL is "new" (airlock_core and airlock-stats on --path) or "old" (guard.py and friends on --path).
"""

from __future__ import annotations

import contextlib
import gzip
import hashlib
import io
import json
import os
import random
import re
import shutil
import struct
import sys
import time
import zlib
from pathlib import Path

FIXED_MTIME = 1_700_000_000
EXTRA_IDS = ["00012345", "12345678", "0042", "17", "123", "000777", "98765", "AB12", "X9", "S-ABC-0001", "lib_7781"]
WORDS = ["the", "sample", "failed", "QC", "mean", "age", "tangles", "p", "=", "0.05", "n", "40", "chr1", "rs1000",
         "NA", "Error:", "KeyError", "value", "row", "x", "GTX", "AD", "NCI", "90+", "2001-05-03", "a,b", "c\td"]


def load(impl: str) -> dict:
    if impl == "new":
        from airlock_core import guard as G
        from airlock_core import pseudo_ids as P
    else:
        import guard as G
        import pseudo_ids as P
    import classify
    import common
    import export
    import inventory
    import runner_output
    import server
    return dict(G=G, P=P, server=server, common=common, export=export, runner_output=runner_output,
                inventory=inventory, classify=classify)


# ---------------------------------------------------------------- generated inputs
def id_list() -> list[str]:
    return [f"GTX-{i:04d}" for i in range(1, 41)] + EXTRA_IDS


def guard_strings(rng: random.Random) -> list[str]:
    out: set[str] = set()
    for i in id_list():
        out |= {i, i.lower(), i.upper(), i.replace("-", "_"), i.replace("-", ""), f"{i}_R1.fastq.gz", f"x{i}y",
                f"{i}.bam", f"sample {i} failed", i[:-1], i + "0", "0" + i, f"{i}_dlpfc", f"'{i}'"}
        if i.isdigit():
            out |= {i.lstrip("0") or "0", f"{i}.5", f"0.{i}", f"1{i}", f"{i}1", f"{int(i) + 1}"}
    for n in range(1, 13):
        for _ in range(12):
            out.add("".join(rng.choice("0123456789") for _ in range(n)))
    pool = WORDS + id_list() + [str(rng.randint(0, 99999)) for _ in range(30)]
    for _ in range(250):
        out.add(" ".join(rng.choice(pool) for _ in range(rng.randint(1, 12))))
    return sorted(out)


AGE_COLS = ["age", "age_death", "age_at_death", "age_bl", "age_at_visit", "age_first_ad_dx", "age_at_onset",
            "age_baseline", "age_at_diagnosis", "AgeAtDeath", "Age_Death"]
DATE_COLS = ["date", "dob", "birth_date", "visit_date", "death_date", "Visit_Date"]
GEO_COLS = ["zip", "ZipCode", "city", "county", "address", "state"]
PERSON_COLS = ["sex", "Sex", "msex", "gender", "race", "ethnicity", "spanish", "hispanic", "educ", "educ_years",
               "education", "apoe4", "apoe_genotype", "bmi", "weight", "height", "smoking", "pmi", "dx", "cogdx",
               "diagnosis", "sexton", "dxa", "ageing"]
STAT_COLS = ["n", "mean_age", "p.value", "logFC", "nCases", "beta", "sd_tangles", "count", "q"]
OTHER_COLS = ["tangles", "amyloid", "gene", "group", "phenotype", "score", "notes", "projid", "sample_id", "batch"]


def cell(col: str, rng: random.Random) -> str:
    c = col.lower()
    if c in {a.lower() for a in AGE_COLS}:
        return str(rng.choice([50, 85, 89, "89.0", "89.5", 90, 93, 105, "90+", "NA", ""]))
    if c in {d.lower() for d in DATE_COLS}:
        return rng.choice(["2001", "1999", "2001-05-03", "05/03/2001", "2001.0", "NA", ""])
    if c in {g.lower() for g in GEO_COLS}:
        return rng.choice(["99999", "XX", "NA", "x"])
    if c in ("projid", "sample_id"):
        return rng.choice(id_list())
    if c == "notes":
        return rng.choice(["fine", "see GTX-0003", "age 93", "NA"])
    return str(rng.choice([0, 1, 2, 3.5, 12, 0.001, "AD", "NCI", "M", "F"]))


def tables(rng: random.Random, k: int) -> list[tuple[str, str]]:
    """(suffix, text) pairs: delimited, Markdown and JSON tables mixing rule columns, person columns and stats."""
    cols = AGE_COLS + DATE_COLS + GEO_COLS + PERSON_COLS + STAT_COLS + OTHER_COLS
    out = []
    for _ in range(k):
        header = rng.sample(cols, rng.randint(1, 4))
        n = rng.choice([1, 5, 9, 10, 12, 30])
        rows = [[cell(c, rng) for c in header] for _ in range(n)]
        fmt = rng.choice([".csv", ".tsv", ".txt", ".md", ".json", ".json"])
        if fmt == ".csv":
            text = "\n".join(",".join(r) for r in [header, *rows]) + "\n"
        elif fmt == ".tsv":
            text = "\n".join("\t".join(r) for r in [header, *rows]) + "\n"
        elif fmt == ".txt":
            text = "\n".join(" ".join(v or "NA" for v in r) for r in [header, *rows]) + "\n"
        elif fmt == ".md":
            text = "# t\n\n| " + " | ".join(header) + " |\n|" + "---|" * len(header) + "\n" + \
                   "".join("| " + " | ".join(r) + " |\n" for r in rows)
        else:
            shape = rng.choice(["records", "split", "columns"])
            if shape == "records":
                text = json.dumps([dict(zip(header, r)) for r in rows])
            elif shape == "split":
                text = json.dumps({"columns": header, "data": rows})
            else:
                text = json.dumps({h: [r[i] for r in rows] for i, h in enumerate(header)})
        out.append((fmt, text))
    return out


def gz(text: str) -> bytes:
    """gzip with stored (uncompressed) deflate blocks and a fixed header: the same bytes on every platform.
    gzip.compress() output depends on the zlib build (the header's OS byte, and with zlib-ng the stream)."""
    data = text.encode()
    out = bytearray(b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\xff")  # no name, mtime 0, OS unknown
    blocks = [data[i:i + 65535] for i in range(0, len(data), 65535)] or [b""]
    for i, block in enumerate(blocks):
        out += bytes([i == len(blocks) - 1]) + struct.pack("<HH", len(block), len(block) ^ 0xFFFF) + block
    return bytes(out + struct.pack("<II", zlib.crc32(data), len(data) & 0xFFFFFFFF))


def make_generated_root(root: Path, rng: random.Random) -> None:
    """A data root of edge cases: summaries for read_summary/export, tables for describe/value/shape counts, docs."""
    (root / "meta").mkdir(parents=True)
    (root / "meta" / "sample_ids.txt").write_text("\n".join(id_list()) + "\n")
    summ = root / "projects" / "gen" / "summary"
    summ.mkdir(parents=True)
    for i, (suffix, text) in enumerate(tables(rng, 160)):
        if i % 5 == 0 and suffix != ".json":
            (summ / f"t{i:03d}{suffix}.gz").write_bytes(gz(text))
        else:
            (summ / f"t{i:03d}{suffix}").write_text(text)
    (summ / "free_text.txt").write_text("Results look fine for most samples.\nSample GTX-0007 was dropped.\n")
    (summ / "short_id.txt").write_text("group\tn\nA\t17\nB\t123\n")
    tab = root / "tables"
    tab.mkdir()
    for i in range(24):  # small cells: categories with 1..12 members, few-row numeric tables, ID and text columns
        n = rng.choice([1, 2, 3, 6, 20, 60])
        cats = [rng.choice(["a", "b", "c", "d", "rare"]) for _ in range(n)]
        lines = ["projid\tcat\tage_death\tvisit_date\tscore\tnote"]
        for j in range(n):
            lines.append("\t".join([rng.choice(id_list()), cats[j], str(rng.choice([70, 89, 93, 101])),
                                    rng.choice(["2001", "2001-05-03"]), f"{rng.random():.3f}",
                                    rng.choice(["ok", "GTX-0002 low", "free text, with comma", "NA"])]))
        (tab / f"small_{i:02d}.tsv").write_text("\n".join(lines) + "\n")
    wide = ["gene\t" + "\t".join(id_list()[:12])] + [f"G{k}\t" + "\t".join(str(rng.randint(0, 9)) for _ in range(12))
                                                     for k in range(30)]
    (tab / "matrix_sample_columns.tsv").write_text("\n".join(wide) + "\n")
    (tab / "lines.txt").write_text("\n".join(" ".join(rng.choice(WORDS + id_list()) for _ in range(6))
                                             for _ in range(40)) + "\n")
    for name in ["GTX-0005_R1.fastq.gz.txt", "00012345_counts.csv", "lib_7781.tsv", "batch_17.csv"]:
        (tab / name).write_text("a,b\n1,2\n")
    docs = root / "docs"
    docs.mkdir()
    (root / "meta" / "docs.txt").write_text("docs/*_catalog.csv   Catalogs\ndocs/*.md   Notes\n")
    (docs / "clean_catalog.csv").write_text("variable,description\ntangles,Tau tangle density\nage_death,Age at death\n")
    (docs / "leaky_catalog.csv").write_text("variable,description\nx,example GTX-0009\n")
    (docs / "ages_catalog.csv").write_text("variable,age_death\nx,93\n")
    (docs / "short_catalog.csv").write_text("variable,n\nx,17\n")
    (docs / "notes.md").write_text("# Notes\n\nTau in the cohort.\n\n| age | sex |\n|---|---|\n" + "| 70 | 1 |\n" * 12)


# ---------------------------------------------------------------- running the implementation
TIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?( ?[A-Z]{2,5}|[+-]\d{2}:?\d{2})?")


def normalize(text: str, work: Path) -> str:
    return TIME_RE.sub("<TIME>", str(text).replace(str(work), "<WORK>"))


def fix_times(root: Path) -> None:
    for p in sorted(root.rglob("*"), reverse=True):
        if not p.is_symlink():
            os.utime(p, (FIXED_MTIME, FIXED_MTIME))
    for meta in root.rglob("*.stats/metadata.json"):  # omics sidecars: the .rds time must match the sidecar
        rds = meta.parent.with_suffix(".rds")
        if rds.is_file():
            t = json.loads(meta.read_text())["source"]["mtime"]
            os.utime(rds, (t, t))


def content_hash(p: Path) -> str:
    """Hash of a file's content; for gzip files, of the decompressed content, since the compressed bytes
    depend on the zlib build (the recording must be the same on every platform)."""
    b = p.read_bytes()
    if b[:2] == b"\x1f\x8b":
        try:
            b = b"gzip:" + gzip.decompress(b)
        except (OSError, EOFError):
            pass
    return hashlib.sha256(b).hexdigest()[:16]


def files_under(root: Path) -> list[str]:
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def run(impl: str, work: Path, roots: list[Path], rules_files: list[Path]) -> dict[str, str]:
    os.environ["TZ"] = "UTC"
    time.tzset()
    rng = random.Random(7)
    work.mkdir(parents=True, exist_ok=True)
    gen = work / "roots" / "gen"
    if gen.exists():
        shutil.rmtree(gen)
    make_generated_root(gen, rng)
    data_roots = {"gen": gen}
    for r in roots:
        dst = work / "roots" / r.name
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(r, dst, symlinks=True)
        data_roots[r.name] = dst
    for r in data_roots.values():
        fix_times(r)
    id_file = gen / "meta" / "sample_ids.txt"
    os.environ["SAMPLE_ID_FILE"] = str(id_file)
    os.environ.setdefault("PRIVACY_PROFILE", "none")  # required to import the server; the rules are set below
    m = load(impl)
    G, server = m["G"], m["server"]
    guard = G.IdGuard(id_file)
    guard.ensure()
    rules = G.PrivacyRules(rules_files if len(rules_files) > 1 else rules_files[0])
    server.CTX.guard = guard
    server.RULES = rules
    server.DOCS_FILE = None
    server.LOG_DIR = work / "logs" / impl
    out: dict[str, str] = {}

    def put(key: str, fn) -> None:
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                v = fn()
        except Exception as e:  # a crash is a decision too
            v = f"<exception {type(e).__name__}: {e}>"
        printed = buf.getvalue()
        out[key] = normalize(f"{v}" + (f"\n<stdout>\n{printed}" if printed else ""), work)

    # IDs
    for s in guard_strings(rng):
        put(f"guard|{s!r}", lambda s=s: json.dumps([guard.is_id(s), guard.contains_id(s), guard.mask(s),
                                                    guard.text_has_id(s, strict=True),
                                                    guard.text_has_id(s, strict=False)]))
    # Column rules
    for i, (suffix, text) in enumerate(tables(random.Random(11), 3000)):
        def check(suffix=suffix, text=text):
            try:
                rules.check_text(text, suffix)
                return "ok"
            except G.UserError as e:
                return f"refused: {e}"
        put(f"rules|{i:04d}{suffix}|{text[:60]!r}", check)
    # Minimum cells and number format
    for n in range(0, 12):
        put(f"cells|small|{n}", lambda n=n: m["common"].small(n, server.CTX))
    for x in [0, 1, -1, 0.000123456, 123456789, 1e-300, float("nan"), float("inf"), "x", None, 89.99999, 2 / 3]:
        put(f"cells|sig|{x!r}", lambda x=x: m["common"].sig(x))
    # The final check and safe errors
    texts = guard_strings(random.Random(3))[:300] + ["x" * 60000]

    def raiser(exc):
        def f():
            raise exc
        return f
    fns = [(f"text|{t[:50]!r}", (lambda t=t: t)) for t in texts]
    fns += [("usererror", raiser(G.UserError("No such column."))), ("keyerror", raiser(KeyError("GTX-0004 93"))),
            ("valueerror", raiser(ValueError("could not convert 'GTX-0001'")))]
    for name, fn in fns:
        put(f"release|{name}", lambda name=name, fn=fn: server._run("t", {"n": name}, fn))
    put("release|log", lambda: json.dumps(sorted({(r["status"], r["chars"]) for r in map(
        json.loads, (server.LOG_DIR / "calls.jsonl").read_text().splitlines())})))

    # Every file through every tool
    for rname, root in data_roots.items():
        server.DATA_ROOT = root.resolve()
        put(f"{rname}|list_files|recursive", lambda: server.list_files("", recursive=True, max_entries=2000))
        dirs = sorted({str(Path(f).parent) for f in files_under(root)})
        for d in dirs:
            put(f"{rname}|list_files|{d}", lambda d=d: server.list_files("" if d == "." else d))
        for f in files_under(root):
            put(f"{rname}|describe_file|{f}", lambda f=f: server.describe_file(f))
            put(f"{rname}|file_info|{f}", lambda f=f: server.file_info(f))
            put(f"{rname}|shape_counts|{f}", lambda f=f: server.shape_counts(f))
            put(f"{rname}|shape_lines|{f}", lambda f=f: server.shape_counts(f, mode="lines"))
            try:
                p = root / f
                fmt = server._resolve_format(p, {})
                cols = [str(c) for c in fmt.load_table(p, server.CTX, {}).columns][:8] if fmt.load_table else []
            except Exception:
                cols = []
            for c in cols:
                put(f"{rname}|value_counts|{f}|{c}", lambda f=f, c=c: server.value_counts(f, c))
        for summ in sorted(root.glob("projects/*/summary")):
            proj = summ.parent.name
            for f in sorted(p.name for p in summ.iterdir() if p.is_file()):
                put(f"{rname}|read_summary|{proj}|{f}", lambda proj=proj, f=f: server.read_summary(proj, f))

            def do_export(summ=summ, proj=proj, rname=rname):
                dest = work / "export" / impl / rname / proj
                if dest.exists():
                    shutil.rmtree(dest)
                dest.mkdir(parents=True)
                res = m["export"].export(summ, dest, [])
                got = sorted((str(p.relative_to(dest)), content_hash(p)) for p in dest.rglob("*") if p.is_file())
                return json.dumps([list(res), got])
            put(f"{rname}|export|{proj}", do_export)
        for docroot in [root / "docs", root]:
            if (docroot / "meta" / "docs.txt").is_file():
                server.DATA_ROOT = docroot.resolve()
                put(f"{rname}|read_doc|{docroot.name}|list", lambda: server.read_doc())
                for w in ["tau", "the", "GTX", "age", "x"]:
                    put(f"{rname}|read_doc|{docroot.name}|search|{w}", lambda w=w: server.read_doc("", search=w))
                for f in files_under(docroot):
                    put(f"{rname}|read_doc|{docroot.name}|{f}", lambda f=f: server.read_doc(f))
        server.DATA_ROOT = root.resolve()
        # inventory (masked list) and the rule labels of classify
        inv = work / "inventory" / impl / rname
        if inv.exists():
            shutil.rmtree(inv)
        inv.mkdir(parents=True)
        with contextlib.redirect_stderr(io.StringIO()):
            put(f"{rname}|inventory|status", lambda: m["inventory"].main([str(inv), f"{root}=/host/{rname}"]))
        put(f"{rname}|inventory|tsv", lambda: (inv / "inventory.tsv").read_text()
            if (inv / "inventory.tsv").is_file() else "<nothing written>")
        if (inv / "inventory_full.tsv").is_file():
            import csv
            with open(inv / "inventory_full.tsv") as fh:
                for row in csv.DictReader(fh, delimiter="\t"):
                    put(f"{rname}|classify_rule|{row['path']}", lambda row=row: m["classify"].rule(row))

    # Runner logs
    logs = work / "runner_logs"
    logs.mkdir(exist_ok=True)
    for i, t in enumerate(guard_strings(random.Random(5))[:200]):
        f = logs / f"{i:03d}.log"
        f.write_text(f"step 1\n{t}\nError in x: {t}\nKeyError: '{t}'\n")
        put(f"runner_output|{i:03d}", lambda f=f: m["runner_output"].main(["x", str(f), "1", "SHOWN"]))

    # Omics sidecars: when the .rds counts as changed since its sidecar was written
    def stale_case(src: Path, dst: Path, change) -> None:
        if dst.exists():
            shutil.rmtree(dst)
        (dst / "omics").mkdir(parents=True)
        rds = dst / "omics" / src.name
        shutil.copy2(src, rds)
        shutil.copytree(src.with_suffix(".stats"), rds.with_suffix(".stats"))
        meta = rds.with_suffix(".stats") / "metadata.json"
        info = json.loads(meta.read_text())
        t = info["source"]["mtime"]
        os.utime(rds, (t, t))
        change(rds, meta, info, t)

    def set_source(meta: Path, info: dict, **kv) -> None:
        info["source"].update(kv)
        meta.write_text(json.dumps(info))

    def same_size_other_content(rds: Path) -> None:
        st = rds.stat()
        b = bytearray(rds.read_bytes())
        b[-1] ^= 0xFF
        rds.write_bytes(bytes(b))
        os.utime(rds, ns=(st.st_atime_ns, st.st_mtime_ns))

    def sha(rds: Path) -> str:
        return hashlib.sha256(rds.read_bytes()).hexdigest()

    stale_cases = {
        "current": lambda r, m, i, t: None,
        "newer_60s": lambda r, m, i, t: os.utime(r, (t + 60, t + 60)),
        "newer_1.5s": lambda r, m, i, t: os.utime(r, (t + 1.5, t + 1.5)),
        "older_1.5s": lambda r, m, i, t: os.utime(r, (t - 1.5, t - 1.5)),
        "older_1h": lambda r, m, i, t: os.utime(r, (t - 3600, t - 3600)),
        "resized": lambda r, m, i, t: (r.write_bytes(r.read_bytes() + b"\0"), os.utime(r, (t, t))),
        "same_size_and_time": lambda r, m, i, t: same_size_other_content(r),
        "same_size_and_time_no_hash": lambda r, m, i, t: (i["source"].pop("sha256", None), m.write_text(json.dumps(i)),
                                                          same_size_other_content(r)),
        "sha256_removed": lambda r, m, i, t: (i["source"].pop("sha256", None), m.write_text(json.dumps(i))),
        "sha256_matches": lambda r, m, i, t: set_source(m, i, sha256=sha(r)),
        "sha256_matches_uppercase": lambda r, m, i, t: set_source(m, i, sha256=sha(r).upper()),
        "sha256_differs": lambda r, m, i, t: (set_source(m, i, sha256=sha(r)), same_size_other_content(r)),
        "sha256_malformed": lambda r, m, i, t: set_source(m, i, sha256="abc"),
        "sha256_null": lambda r, m, i, t: set_source(m, i, sha256=None),
        "no_metadata": lambda r, m, i, t: m.unlink(),
        "no_sidecar_folder": lambda r, m, i, t: shutil.rmtree(m.parent),
        "metadata_unparsable": lambda r, m, i, t: m.write_text("{"),
        "format_version_2": lambda r, m, i, t: m.write_text(json.dumps({**i, "format_version": 2})),
        "no_size": lambda r, m, i, t: (i["source"].pop("size"), m.write_text(json.dumps(i))),
    }
    for rname, root in data_roots.items():
        src = root / "omics" / "dummy_expr.rds"
        if not src.with_suffix(".stats").is_dir():
            continue
        for case, change in stale_cases.items():
            dst = work / "stale" / rname / case
            stale_case(src, dst, change)
            server.DATA_ROOT = dst.resolve()
            put(f"stale|{rname}|{case}", lambda: server.describe_file("omics/dummy_expr.rds"))

    # Pseudo-IDs (deterministic parts)
    P = m["P"]
    mp = work / f"pseudo_{impl}.tsv"
    mp.write_text("real_id\tpseudo_id\nGTX-0001\tP0412\nGTX-0002\tP7731\n00012345\tP0099\n")
    pm = P.PseudoIdMap.load(mp)
    for name, ids in [("known", ["GTX-0001", "gtx_0002", "00012345"]), ("unknown", ["GTX-0003"]),
                      ("zeroless", ["12345"]), ("empty", [])]:
        put(f"pseudo|to_pseudo|{name}", lambda ids=ids: pm.to_pseudo(ids))
    for name, ids in [("known", ["P0412", "p7731"]), ("unknown", ["P0001"]), ("bad", ["GTX-0001"])]:
        put(f"pseudo|to_real|{name}", lambda ids=ids: pm.to_real(ids))
    put("pseudo|assign|existing", lambda: (lambda r: [len(r[0]), r[1]])(P.assign(mp, ["GTX-0001"], guard)))
    put("pseudo|assign|not_in_list", lambda: P.assign(mp, ["NOT-AN-ID-1"], guard))
    put("pseudo|assign|new_shape", lambda: (lambda r: [r[1], sorted({re.sub(r"\d", "9", p) for _, p in r[0].pairs})])(
        P.assign(mp, ["GTX-0005", "GTX-0006"], guard)))
    return out


def main(argv: list[str]) -> int:
    args, rules, paths = [], [], []
    it = iter(argv[1:])
    for a in it:
        if a == "--rules":
            rules.append(Path(next(it)))
        elif a == "--path":   # folders to import the implementation from, first wins
            paths.append(next(it))
        else:
            args.append(a)
    sys.path[:0] = paths
    impl, work, out_file, *roots = args
    res = run(impl, Path(work), [Path(r) for r in roots], rules)
    Path(out_file).write_text(json.dumps(res, indent=0, sort_keys=True))
    print(f"{impl}: {len(res)} decisions")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
