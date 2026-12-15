"""The demo cohort (demo/cohort/make_demo_cohort.R) and its registry (demo/registry/demo_v1.json): the files have
the layout the demo uses, the answer key stays out of the data, and the puzzle works: the planted associations are
found by airlock-questions' engine, the confounder only without age adjustment, the sex-specific effect in one sex.
Skipped when R or its packages are missing."""

import gzip
import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "demo" / "cohort" / "make_demo_cohort.R"
REGISTRY = ROOT / "demo" / "registry" / "demo_v1.json"
QDIR = ROOT / "airlock-questions"
PACKAGES = ["jsonlite", "openssl", "survival", "MASS", "lme4"]
RULES = {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160}
SEED = 1234


def _r_ready() -> bool:
    if shutil.which("Rscript") is None:
        return False
    code = "q(status = !all(sapply(c(%s), requireNamespace, quietly = TRUE)))" % ",".join(f'"{p}"' for p in PACKAGES)
    return subprocess.run(["Rscript", "--vanilla", "-e", code], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _r_ready(), reason="R or its packages are missing")


def _engine():
    spec = importlib.util.spec_from_file_location("questions_engine", QDIR / "questions" / "engine.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def generate(tmp: Path, seed: int = SEED) -> Path:
    subprocess.run(["Rscript", "--vanilla", str(GENERATOR), "--seed", str(seed), "--data", str(tmp / "Data"),
                    "--key", str(tmp / "key"), "--sample", str(tmp / "sample")], check=True, capture_output=True)
    return tmp


@pytest.fixture(scope="module")
def cohort(tmp_path_factory):
    return generate(tmp_path_factory.mktemp("demo"))


def r_json(code: str):
    out = subprocess.run(["Rscript", "--vanilla", "-e", code], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def columns(rds: Path) -> list[str]:
    return r_json(f'cat(jsonlite::toJSON(names(readRDS("{rds}"))))')


# ---------------------------------------------------------------- files and answer key
def test_layout(cohort):
    for side in ("Data", "sample"):
        for f in ("Phenotype/Demo/people.rds", "Phenotype/Demo/visits.rds", "Proteomics/DemoPanel/proteins.csv.gz"):
            assert (cohort / side / f).is_file(), (side, f)
    assert (cohort / "key" / "answer_key.json").is_file()
    assert not (cohort / "sample" / "meta").exists()


def test_ids_are_in_the_sample_list_and_dummy_ids_are_not(cohort):
    ids = (cohort / "Data" / "meta" / "sample_ids.txt").read_text().split()
    assert len(ids) == len(set(ids)) == 3000 and all(i.startswith("P") for i in ids)
    with gzip.open(cohort / "Data" / "Proteomics" / "DemoPanel" / "proteins.csv.gz", "rt") as f:
        prot_ids = [line.split(",")[0].strip('"') for line in f][1:]
    assert set(prot_ids) <= set(ids)
    with gzip.open(cohort / "sample" / "Proteomics" / "DemoPanel" / "proteins.csv.gz", "rt") as f:
        dummy_ids = {line.split(",")[0].strip('"') for line in f} - {"participant_id"}
    assert dummy_ids and all(i.startswith("D") for i in dummy_ids) and not dummy_ids & set(ids)


def test_registry_columns_exist_in_both_sides(cohort):
    reg = json.loads(REGISTRY.read_text())
    needed = {"people": set(), "visits": {"years_since_entry"}}
    for v in reg["variables"].values():
        d = v["derivation"]
        needed[d["source"]] |= {d.get("column") or d.get("value") or d.get("status")}
    for side in ("Data", "sample"):
        for source, cols in needed.items():
            have = set(columns(cohort / side / "Phenotype" / "Demo" / f"{source}.rds"))
            assert cols <= have and "participant_id" in have, (side, source, cols - have)


def test_answer_key_is_not_in_the_data(cohort):
    key = json.loads((cohort / "key" / "answer_key.json").read_text())
    assert key["seed"] == SEED and len(key["associations"]) == 9 and len(key["proteins"]) == 7
    attrs = r_json(f'p <- readRDS("{cohort}/Data/Phenotype/Demo/people.rds"); '
                   'cat(jsonlite::toJSON(setdiff(names(attributes(p)), c("names", "class", "row.names"))))')
    assert attrs == []
    for f in (cohort / "Data").rglob("*"):
        if f.is_file() and f.suffix in {".txt", ".csv"}:
            assert "seed" not in f.read_text().lower()


def test_same_seed_same_cohort_other_seed_other_puzzle(tmp_path, cohort):
    again = generate(tmp_path / "again")
    other = generate(tmp_path / "other", seed=SEED + 1)
    key = lambda d: json.loads((d / "key" / "answer_key.json").read_text())
    assert key(again) == key(cohort)
    assert (again / "Data/meta/sample_ids.txt").read_text() == (cohort / "Data/meta/sample_ids.txt").read_text()
    assert key(other)["associations"][4:] != key(cohort)["associations"][4:]


# ---------------------------------------------------------------- the registry and the puzzle
def test_registry_follows_the_schema():
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(json.loads(REGISTRY.read_text()),
                        json.loads((QDIR / "registry" / "schema.json").read_text()))


@pytest.fixture(scope="module")
def answers(cohort):
    reg = json.loads(REGISTRY.read_text())
    key = json.loads((cohort / "key" / "answer_key.json").read_text())
    xs = [k for k, v in reg["variables"].items() if "exposure" in v["roles"]]
    specs = [{"x": x, "y": y, "s": "none"} for x in xs for y in reg["outcomes"]]
    conf = key["confounder"]["exposure"]
    specs += [{"x": conf, "y": y, "s": "none", "covariates": "minimal"} for y in reg["outcomes"]]
    modified = [a for a in key["associations"] if a["modifier"] != "none"]
    specs += [{"x": a["exposure"], "y": a["outcome"], "s": "sex"} for a in modified]
    out = _engine().call({"mode": "run", "registry": str(REGISTRY), "source_files": sources(cohort), "specs": specs,
                          "rules": RULES, "key_names": ["participant_id"]}, timeout=600)
    rows = [r for res in out["results"] for r in res["rows"]]
    return key, rows


def sources(cohort):
    src = {s: str(cohort / "Data" / "Phenotype" / "Demo" / f"{s}.rds") for s in ("people", "visits")}
    return {**src, "proteins": str(cohort / "Data" / "Proteomics" / "DemoPanel" / "proteins.csv.gz")}


def bh(ps):
    m = len(ps)
    order = sorted(range(m), key=lambda i: ps[i])
    adj, running = [0.0] * m, 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, ps[i] * m / rank)
        adj[i] = running
    return adj


@pytest.fixture(scope="module")
def scans(cohort):
    """The protein scans an agent would run with airlock-questions alone: every protein against plaque and the
    memory slope (proteins as exposures, default adjustment) and e4 against every protein (proteins as outcomes)."""
    specs = [{"x": "proteins:*", "y": "plaque_density"}, {"x": "proteins:*", "y": "memory_slope"},
             {"x": "e4", "y": "proteins:*"}]
    out = _engine().call({"mode": "run", "registry": str(REGISTRY), "source_files": sources(cohort), "specs": specs,
                          "rules": RULES, "key_names": ["participant_id"]}, timeout=1200)
    found = {}
    for name, res in zip(["plaque_density", "memory_slope", "e4"], out["results"]):
        rows = [p["rows"][0] for p in res["parts"] if p["rows"][0]["p"] is not None]
        fdr = bh([r["p"] for r in rows])
        found[name] = {(r["x"] if name != "e4" else r["y"]).split(":")[1]: (q, r["effect"]) for r, q in zip(rows, fdr)}
    return json.loads((cohort / "key" / "answer_key.json").read_text()), found


def test_planted_proteins_are_found_by_scans(scans):
    key, found = scans
    for p in key["proteins"]:
        if p["outcome"] == "age":
            continue
        q, effect = found[p["outcome"]][p["protein"]]
        assert q < 0.05 and effect * p["sign"] > 0, p
    age = next(p["protein"] for p in key["proteins"] if p["outcome"] == "age")
    assert found["plaque_density"][age][0] > 0.05  # the age-only protein: gone after age adjustment


def _p(rows, x, y, covariates="sex;age", stratum=None):
    hits = [r for r in rows if r["x"] == x and r["y"] == y and str(r["covariates"]).startswith(covariates)
            and r.get("stratum") == stratum]
    assert len(hits) == 1, (x, y, covariates, stratum, len(hits))
    return hits[0]


def test_planted_associations_are_found_with_the_right_sign(answers):
    key, rows = answers
    for a in key["associations"]:
        if a["modifier"] == "none":
            r = _p(rows, a["exposure"], a["outcome"])
            assert r["p"] < 1e-3 and (r["effect"] > 0) == (a["sign"] > 0), a


def test_the_sex_specific_effect_shows_in_one_sex(answers):
    key, rows = answers
    (a,) = [a for a in key["associations"] if a["modifier"] != "none"]
    other = {"F": "M", "M": "F"}[a["modifier"]]
    assert _p(rows, a["exposure"], a["outcome"], "age", a["modifier"])["p"] < 1e-4
    assert _p(rows, a["exposure"], a["outcome"], "age", other)["p"] > .01


def test_the_confounder_vanishes_after_age_adjustment(answers):
    key, rows = answers
    conf = key["confounder"]["exposure"]
    outcomes = {r["y"] for r in rows}
    crude = [_p(rows, conf, y, "site")["p"] for y in outcomes]
    adjusted = [_p(rows, conf, y)["p"] for y in outcomes]
    assert min(crude) < 1e-6 and min(adjusted) > 1e-3


def test_few_false_positives(answers):
    key, rows = answers
    planted = {(a["exposure"], a["outcome"]) for a in key["associations"]}
    default = [r for r in rows if str(r["covariates"]).startswith("sex;age") and r.get("stratum") is None]
    false = [(r["x"], r["y"]) for r in default if (r["x"], r["y"]) not in planted and r["p"] < 1e-4]
    assert len(false) <= 1, false
