"""Label inventory rows with rules, and a local LLM for the ones rules cannot decide.

Runs on the real-data side (`lab.sh classify`): a container on the local LLM server's internal network
calls its OpenAI-compatible endpoint (e.g. vLLM) directly, and has no other network. The model must run
on your own hardware: it reads file contents. Only a label from a fixed list goes into inventory.tsv
(the list the agent sees). The model's one-line reason may quote the data, so it goes only to
inventory_full.tsv.

Rules first, the local LLM only for what is left:
  code and config formats or names   -> code
  figures / documents                -> figure / document
  IDs in the content (ids_long > 0)  -> individual
  folder rows with IDs in file names -> individual
  binary, empty, unreadable          -> (blank: judge by format and location)
  other text files (mostly tables)   -> LLM: aggregate | individual | reference | unsure
An answer outside the list, or a failed request, becomes unsure. Unsure means: treat as individual-level.

Usage: python classify.py INVENTORY_DIR SCAN_PATH=ROOT [...] --url URL --model NAME [--key-file F]
                          [--key-name VAR] [--workers 4]
       python classify.py --canary TEXT --url URL --model NAME [--key-file F] [--key-name VAR]
SCAN_PATH=ROOT maps a root as written in inventory_full.tsv to where it is mounted here.
--key-file is an env file with a line VAR=key (VAR is --key-name, default VLLM_API_KEY).
--canary sends one harmless request containing TEXT, so the caller can check that the server's log
does not record request text before any real data is sent.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import sys
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import inventory
from airlock_core import settings
from airlock_core.guard import IdGuard, UserError

LABELS = ["aggregate", "individual", "reference", "unsure"]
CODE = {"r", "py", "sh", "bash", "rmd", "qmd", "ipynb", "smk", "nf", "wdl", "sql", "pl", "jl", "m", "sbatch",
        "slurm", "job", "toml", "yaml", "yml", "cfg", "ini", "conf", "makefile", "snakefile", "dockerfile",
        "containerfile"}
CODE_NAMES = {".gitignore", ".gitattributes", ".gitmodules", ".dockerignore", ".rprofile", ".lintr", ".editorconfig",
              ".mcp.json", "makefile", "snakefile", "dockerfile", "containerfile", "description", "namespace"}
FIGURE = {"png", "jpg", "jpeg", "pdf", "svg", "tif", "tiff", "gif", "eps"}
DOCUMENT = {"md", "html", "docx", "pptx", "rtf"}
EXTRA = ["label", "label_by", "reason"]
HEAD_LINES, LINE_CHARS, PEEK = 30, 400, 2 * 2**20

SYSTEM = """You label one data file from a biomedical research project, to decide whether it must stay in \
protected storage. Answer with one label:
- individual: one row or one column per participant or sample, even without IDs. For example phenotype or \
clinical tables, expression or methylation matrices, genotypes, per-sample QC, residuals, scores or predictions \
per person.
- aggregate: values summarized over groups of people. For example counts, means, test statistics, p-values or \
effect sizes per gene, variant or protein; model coefficients; eQTL or GWAS summary statistics.
- reference: not about the participants. For example gene annotations, pathway or gene lists, parameter tables.
- unsure: you cannot tell.
A table without IDs can still be individual: many numeric columns (or rows) with anonymous or numbered names, \
or columns like age, sex or diagnosis, usually mean one per person. A per-gene table is aggregate only if it has \
no per-person columns. When in doubt, answer unsure. Keep the reason short and do \
not copy values from the file into it."""

SCHEMA = {
    "type": "object",
    "properties": {"label": {"type": "string", "enum": LABELS}, "reason": {"type": "string", "maxLength": 200}},
    "required": ["label", "reason"],
}


def rule(row: dict) -> str | None:
    """A label decided without reading the file, or None if the local LLM should look at it."""
    fmt = row.get("format", "").lower().removesuffix(".gz")
    if row["kind"] == "dir":
        named = row.get("id_in_name", "0").split()[0]
        return "individual" if int(row.get("ids_long") or 0) or named not in ("0", "no") else None
    if row["kind"] != "file":
        return None
    if fmt in CODE or Path(row["path"]).name.lower() in CODE_NAMES:
        return "code"
    if fmt in FIGURE:
        return "figure"
    if fmt in DOCUMENT:
        return "document"
    if int(row.get("ids_long") or 0):
        return "individual"
    return None


def needs_llm(row: dict) -> bool:
    return row["kind"] == "file" and row.get("read", "").split(" (")[0] in ("text", "gzip text")


def describe(path: Path, row: dict) -> str:
    """What the local LLM sees: shape of the file and its first lines (stays on the real-data side)."""
    with open(path, "rb") as f:
        gz = f.read(2) == b"\x1f\x8b"
    with (gzip.open(path, "rb") if gz else open(path, "rb")) as f:
        data = f.read(PEEK + 1)
    text = data[:PEEK].decode("utf-8", "replace")
    lines = text.splitlines()
    first = next((l for l in lines if l.strip() and not l.startswith("##")), "")
    delim = "\t" if "\t" in first else ","
    more = " (the file continues)" if len(data) > PEEK else ""
    head = "\n".join(l[:LINE_CHARS] for l in lines[:HEAD_LINES])
    return (f"Path: {row['path']}\nFormat: {row.get('format', '')}\nSize: {row.get('size_bytes', '')} bytes\n"
            f"Lines read: {len(lines)}{more}\nFields in the first data line: {len(first.split(delim))}\n\n"
            f"First {HEAD_LINES} lines:\n{head}")


def ask(url: str, model: str, user: str, key: str = "") -> tuple[str, str]:
    body = {"model": model, "temperature": 0, "max_tokens": 300,
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}],
            "response_format": {"type": "json_schema", "json_schema": {"name": "label", "schema": SCHEMA}},
            "chat_template_kwargs": {"enable_thinking": False}}
    headers = {"Content-Type": "application/json"} | ({"Authorization": f"Bearer {key}"} if key else {})
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=300) as r:
        answer = json.loads(json.load(r)["choices"][0]["message"]["content"])
    label = answer.get("label")
    return (label if label in LABELS else "unsure"), str(answer.get("reason", ""))[:200]


def read_tsv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def write_tsv(path: Path, rows: list[dict], columns: list[str], mode: int) -> None:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, columns, delimiter="\t", lineterminator="\n", restval="", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    path.chmod(mode)


def read_key(path: Path | None, name: str = "VLLM_API_KEY") -> str:
    if not path:
        return ""
    for line in path.read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip()
    raise SystemExit(f"classify: no {name} in the key file")


def main(argv: list[str], ask=ask) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("inventory_dir", type=Path, nargs="?")
    ap.add_argument("roots", nargs="*", help="SCAN_PATH=ROOT")
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--key-file", type=Path)
    ap.add_argument("--key-name", default="VLLM_API_KEY", help="the variable in --key-file that holds the key")
    ap.add_argument("--workers", type=int, default=4, help="parallel requests (the server is shared)")
    ap.add_argument("--canary")
    a = ap.parse_args(argv)
    key = read_key(a.key_file, a.key_name)
    if a.canary:
        ask(a.url, a.model, f"Path: {a.canary}.tsv\nFirst lines:\ngene\tvalue\nAPOE\t1", key)
        return 0
    if not a.inventory_dir:
        ap.error("INVENTORY_DIR is required")
    guard = IdGuard(settings.sample_id_file())
    try:
        guard.ensure()
    except UserError as e:
        print(f"classify: {e}", file=sys.stderr)
        return 1
    where = {root: Path(scan) for scan, _, root in (r.partition("=") for r in a.roots)}
    full_path, masked_path = a.inventory_dir / "inventory_full.tsv", a.inventory_dir / "inventory.tsv"
    full, masked = read_tsv(full_path), read_tsv(masked_path)

    todo = []
    for row in full:
        label = rule(row)
        if label:
            row.update(label=label, label_by="rule", reason="")
        elif needs_llm(row):
            if row["root"] not in where:
                print(f"classify: no mount given for a root in the inventory; run it through lab.sh", file=sys.stderr)
                return 1
            todo.append(row)

    def one(row):
        try:
            label, reason = ask(a.url, a.model, describe(where[row["root"]] / row["path"], row), key)
        except Exception as e:  # the message could hold data or paths: keep only the type
            label, reason = "unsure", f"failed: {type(e).__name__}"
        if label not in LABELS:
            label = "unsure"
        row.update(label=label, label_by="llm", reason=reason)

    with ThreadPoolExecutor(a.workers) as pool:
        list(pool.map(one, todo))

    labels = {r["key"]: (r.get("label", ""), r.get("label_by", "")) for r in full}
    for r in masked:
        r["label"], r["label_by"] = labels.get(r["key"], ("", ""))
        assert r["label"] in LABELS + ["code", "figure", "document", ""]
    write_tsv(full_path, full, inventory.COLUMNS + EXTRA, 0o600)
    write_tsv(masked_path, masked, inventory.COLUMNS + EXTRA[:2], 0o644)
    counts = Counter((r.get("label") or "(none)", r.get("label_by") or "-") for r in full)
    print("labels: " + ", ".join(f"{l} by {b} {n}" for (l, b), n in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
