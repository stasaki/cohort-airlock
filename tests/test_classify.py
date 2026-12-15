import csv
import gzip
import os
from pathlib import Path

import pytest

import classify
import inventory

DATA = Path(__file__).resolve().parent / "data"


@pytest.fixture(autouse=True)
def ids(monkeypatch):
    monkeypatch.setenv("SAMPLE_ID_FILE", str(DATA / "dummy_sample_ids.txt"))


@pytest.fixture
def inv(tmp_path):
    """An inventory of a small old-style project (dummy IDs only)."""
    p = tmp_path / "Projects" / "project1"
    for d in ["script", "output", "fastq", "fig"]:
        (p / d).mkdir(parents=True)
    (p / "script/qc.R").write_text("x <- read.csv('a.csv')\n")
    (p / ".gitignore").write_text("*.rds\n")
    (p / "fig/volcano.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00")
    (p / "output/de_results.tsv").write_text("gene\tlogFC\tp\nAPOE\t0.5\t0.001\n")
    (p / "output/pheno.csv").write_text("age,sex,cogdx\n" + "".join(f"{80 + i % 9},F,1\n" for i in range(40)))
    with gzip.open(p / "output/expr.tsv.gz", "wt") as f:
        f.write("gene\tGTX-0001\tGTX-0002\nAPOE\t1\t2\n")
    (p / "output/model.rds").write_bytes(b"X\n\x00\x00")
    for i in range(1, 8):
        (p / f"fastq/GTX-{i:04d}.fastq").write_text("@r\nACGT\n+\nIIII\n")
    out = tmp_path / "inv"
    assert inventory.main([str(out), f"{tmp_path / 'Projects'}=/host/Projects", "--max-files", "5"]) == 0
    return tmp_path, out


def rows(path):
    with open(path) as f:
        return {r["path"]: r for r in csv.DictReader(f, delimiter="\t")}


def run(tmp_path, out, fake):
    seen = []

    def ask(url, model, user, key=""):
        seen.append(user)
        return fake(user)
    assert classify.main([str(out), f"{tmp_path / 'Projects'}=/host/Projects", "--url", "x", "--model", "m"], ask=ask) == 0
    return seen


def fake_llm(user):
    return ("aggregate", "per-gene results 0.001") if "de_results" in user else ("individual", "one row per person")


def test_rules_first_then_the_llm(inv):
    tmp_path, out = inv
    seen = run(tmp_path, out, fake_llm)
    m = rows(out / "inventory.tsv")
    assert (m["project1/script/qc.R"]["label"], m["project1/script/qc.R"]["label_by"]) == ("code", "rule")
    assert m["project1/fig/volcano.png"]["label"] == "figure"
    assert (m["project1/.gitignore"]["label"], m["project1/.gitignore"]["label_by"]) == ("code", "rule")
    assert (m["project1/output/expr.tsv.gz"]["label"], m["project1/output/expr.tsv.gz"]["label_by"]) \
        == ("individual", "rule")                                                        # IDs in content
    assert m["project1/fastq"]["label"] == "individual"                                 # IDs in file names
    assert (m["project1/output/de_results.tsv"]["label"], m["project1/output/de_results.tsv"]["label_by"]) \
        == ("aggregate", "llm")
    assert m["project1/output/pheno.csv"]["label"] == "individual"
    assert m["project1/output/model.rds"]["label"] == ""                                # binary: left to people
    assert len(seen) == 2                                                               # only the two tables


def test_the_llm_sees_the_file_but_reasons_stay_in_the_full_list(inv):
    tmp_path, out = inv
    seen = run(tmp_path, out, fake_llm)
    pheno = next(u for u in seen if "pheno.csv" in u)
    assert "age,sex,cogdx" in pheno and "Lines read: 41" in pheno
    assert "reason" not in (out / "inventory.tsv").read_text().splitlines()[0]
    assert "0.001" not in (out / "inventory.tsv").read_text()
    full = rows(out / "inventory_full.tsv")
    assert full["project1/output/de_results.tsv"]["reason"] == "per-gene results 0.001"
    assert os.stat(out / "inventory_full.tsv").st_mode & 0o777 == 0o600


def test_bad_answers_and_failures_become_unsure(inv):
    tmp_path, out = inv

    def flaky(user):
        if "pheno" in user:
            raise ConnectionError("contains GTX-0001")
        return "public", "made up label"
    run(tmp_path, out, flaky)
    full = rows(out / "inventory_full.tsv")
    assert full["project1/output/pheno.csv"]["label"] == "unsure"
    assert full["project1/output/pheno.csv"]["reason"] == "failed: ConnectionError"
    assert full["project1/output/de_results.tsv"]["label"] == "unsure"                  # "public" is not a label


def test_ask_rejects_labels_outside_the_list(monkeypatch):
    class Resp:
        def __init__(self, content):
            self.body = ('{"choices": [{"message": {"content": %s}}]}' % __import__("json").dumps(content)).encode()

        def read(self, *a):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass
    monkeypatch.setattr(classify.urllib.request, "urlopen",
                        lambda req, timeout: Resp('{"label": "public", "reason": "x"}'))
    assert classify.ask("http://x", "m", "hi") == ("unsure", "x")


def test_key_file_and_canary(tmp_path):
    keys = tmp_path / "keys.env"
    keys.write_text("VLLM_API_KEY=sk-internal\nCLIENT_API_KEY=sk-other\n")
    calls = []
    assert classify.main(["--canary", "canary-abc", "--url", "x", "--model", "m", "--key-file", str(keys)],
                         ask=lambda url, model, user, key="": calls.append((user, key))) == 0
    assert len(calls) == 1 and "canary-abc" in calls[0][0] and calls[0][1] == "sk-internal"


def test_key_name_option(tmp_path):
    keys = tmp_path / "keys.env"
    keys.write_text("VLLM_API_KEY=sk-a\nLLM_KEY=sk-b\n")
    calls = []
    assert classify.main(["--canary", "c", "--url", "x", "--model", "m", "--key-file", str(keys), "--key-name",
                          "LLM_KEY"], ask=lambda url, model, user, key="": calls.append(key)) == 0
    assert calls == ["sk-b"]
