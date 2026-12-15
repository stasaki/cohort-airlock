"""airlock-questions R engine (airlock-questions/r) through its process contract (airlock-questions/engine.py), on
the synthetic toy cohort (tests/questions/toy). Skipped when R or its packages are missing.

The ported engine was also checked against the prototype engine outside this repository: identical rows, counts,
canonical specs and spec_ids for every question of the toy grid (docs/airlock-questions-plan.md, section 7)."""

import copy
import hashlib
import importlib.util
import json
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QDIR = ROOT / "airlock-questions"
TOY = ROOT / "tests" / "questions" / "toy"
TOY_REGISTRY = ROOT / "config" / "registries" / "toy_v0.json"
SOURCES = {"people": str(TOY / "people.rds"), "visits": str(TOY / "visits.rds")}
RULES = {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160}
PACKAGES = ["jsonlite", "openssl", "survival", "MASS", "lme4"]


def _r_ready() -> bool:
    if shutil.which("Rscript") is None:
        return False
    code = "q(status = !all(sapply(c(%s), requireNamespace, quietly = TRUE)))" % ",".join(f'"{p}"' for p in PACKAGES)
    return subprocess.run(["Rscript", "--vanilla", "-e", code], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _r_ready(), reason="R or its packages (%s) are missing" % ", ".join(PACKAGES))


def _load_engine():
    spec = importlib.util.spec_from_file_location("questions_engine", QDIR / "questions" / "engine.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


engine = _load_engine()
REG = json.loads(TOY_REGISTRY.read_text())


def request(mode, specs, registry=TOY_REGISTRY, sources=SOURCES, **kw):
    return {"mode": mode, "registry": str(registry), "source_files": sources, "specs": specs, "rules": RULES,
            "key_names": ["sample_id"], **kw}


def grid():
    exposures = [k for k, v in REG["variables"].items() if "exposure" in v["roles"]]
    return [{"x": x, "y": y, "s": s} for x in exposures for y in REG["outcomes"] for s in ["none", *REG["modifiers"]]]


@pytest.fixture(scope="module")
def ran():
    specs = grid()
    return specs, engine.call(request("run", specs)), engine.call(request("support", specs))


# ---------------------------------------------------------------- info and canonical specs
def test_info():
    a = engine.call({"mode": "info"})["engine"]
    assert re.fullmatch(r"[0-9a-f]{64}", a["engine_hash"]) and set(a["packages"]) == set(PACKAGES)
    assert engine.call({"mode": "info"})["engine"]["engine_hash"] == a["engine_hash"]


INVALID = [
    ({"x": "e4", "y": "plaque_density", "formula": "custom"}, "Unknown field"),
    ({"x": "missing", "y": "plaque_density"}, "Unknown variable"),
    ({"x": "age_entry", "y": "plaque_density"}, "exposure role"),
    ({"x": "e4", "y": "sex_code"}, "outcome role"),
    ({"x": "e4", "y": "plaque_density", "covariates": "missing"}, "Unknown covariate set"),
    ({"x": "e4", "y": "plaque_density", "population": "missing"}, "Unknown population"),
    ({"x": "e4", "y": "plaque_density", "s": "missing"}, "Unknown modifier"),
    ({"x": "e4", "y": "plaque_density", "method": "custom"}, "Unknown method"),
    ({"x": "e4", "y": "plaque_density", "method": "spearman"}, "Unknown method"),
]


def test_invalid_questions_fail_without_data_access():
    no_data = {"people": "/nonexistent/people.rds", "visits": "/nonexistent/visits.rds"}
    out = engine.call(request("canonical", [q for q, _ in INVALID], sources=no_data))
    for (q, pattern), r in zip(INVALID, out["results"]):
        assert not r["ok"] and r["error_class"] == "invalid_spec" and pattern in r["message"], (q, r)


def test_spec_id_is_stable_and_ignores_family(tmp_path):
    q = {"x": "e4", "y": "plaque_density"}
    explicit = {"method": "default", "covariates": "default", "population": "all", "s": "none", **q, "family": "a"}
    r = engine.call(request("canonical", [q, explicit, {**explicit, "family": "b"}, {**q, "s": "sex"}]))["results"]
    ids = [x["spec_id"] for x in r]
    assert ids[0] == ids[1] == ids[2] != ids[3] and re.fullmatch(r"[0-9a-f]{64}", ids[0])
    assert r[0]["canonical"]["covariates"] == ["anxiety_score", "sex_code", "age_at_death", "site"]  # e4 dropped
    edited = tmp_path / "toy.json"
    edited.write_text(TOY_REGISTRY.read_text() + "\n")  # another registry version: another spec_id
    assert engine.call(request("canonical", [q], registry=edited))["results"][0]["spec_id"] != ids[0]


# ---------------------------------------------------------------- the full grid
def test_grid_rows_and_applicability(ran):
    specs, run, _ = ran
    assert len(run["results"]) == len(specs) == 60
    for q, r in zip(specs, run["results"]):
        assert r["ok"], (q, r)
        rows = r["rows"]
        assert len(rows) == (1 if q["s"] == "none" else 3)
        applicable = q["s"] == "none" or REG["modifiers"][q["s"]]["variable"] != q["x"]
        assert all((row["status"] != "not_applicable") == applicable for row in rows), q
    ok = [row for r in run["results"] for row in r["rows"] if row["status"] == "ok"]
    applicable_rows = [row for r in run["results"] for row in r["rows"] if row["status"] != "not_applicable"]
    assert len(ok) >= 0.8 * len(applicable_rows)


def test_support_counts_equal_the_runs_counts(ran):
    _, run, support = ran
    for r, s in zip(run["results"], support["results"]):
        assert s["counts"] == r["counts"]
        for row in r["rows"]:
            for field in ("n", "n_obs", "n_events"):
                assert row[field] == r["counts"][field]


@pytest.mark.parametrize("x, y, value", [
    ("e4", "plaque_density", 1.5), ("anxiety_score", "plaque_density", 0.10),
    ("e4", "memory_z_slope", -0.05), ("e4", "incident_dementia", math.log(2)),
])
def test_planted_effects_are_recovered(ran, x, y, value):
    specs, run, _ = ran
    row = next(r["rows"][0] for q, r in zip(specs, run["results"]) if (q["x"], q["y"], q["s"]) == (x, y, "none"))
    assert row["status"] == "ok" and row["ci_low"] <= value <= row["ci_high"], row


def test_named_population_drops_the_single_level_covariate():
    pyreadr = pytest.importorskip("pyreadr")
    north = int((next(iter(pyreadr.read_r(SOURCES["people"]).values()))["site"] == "North").sum())
    rows = engine.call(request("run", [{"x": "e4", "y": "plaque_density", "population": "north"}]))["results"][0]["rows"]
    assert rows[0]["n"] == north < 400 and rows[0]["population"] == "North only, model complete cases"
    assert "site" not in rows[0]["covariates"].split(";")


def test_rows_carry_data_and_engine_identity():
    out = engine.call(request("run", [{"x": "e4", "y": "infarct"}]))
    row = out["results"][0]["rows"][0]
    expected = ";".join(hashlib.sha256(Path(SOURCES[s]).read_bytes()).hexdigest() for s in REG["sources"])
    assert out["data_hash"] == row["data_hash"] == expected  # the server can compute it without R
    assert row["code_hash"] == out["engine"]["engine_hash"] and out["data_version"] == "people.rds;visits.rds"


# ---------------------------------------------------------------- the engine's own scan of its source keys
def test_engine_scan_finds_source_keys_in_rows(tmp_path):
    """A label that equals a value of the source key (toy person ids are not in the sample ID list)."""
    reg = copy.deepcopy(REG)
    reg["modifiers"]["sex"]["reference"] = "T0007"
    f = tmp_path / "toy.json"
    f.write_text(json.dumps(reg))
    r = engine.call(request("run", [{"x": "e4", "y": "plaque_density", "s": "sex"}], registry=f))["results"][0]
    assert r["cell_hits"]["n_exact"] >= 1
    clean = engine.call(request("run", [{"x": "e4", "y": "plaque_density", "s": "sex"}]))["results"][0]
    assert not any(clean["cell_hits"].values())


# ---------------------------------------------------------------- errors, isolation
def test_data_errors_keep_their_message_out():
    logged = []
    with pytest.raises(engine.EngineError) as e:
        engine.call(request("run", [{"x": "e4", "y": "infarct"}], sources={"people": "/nonexistent.rds",
                                                                           "visits": SOURCES["visits"]}),
                    log=logged.append)
    assert e.value.category == "data" and e.value.message is None
    assert "prepare_data" in "".join(logged)  # the reason is in the server's log only


def test_registry_and_request_errors_are_reported():
    with pytest.raises(engine.EngineError) as e:
        engine.call(request("canonical", [], registry=ROOT / "README.md"), log=lambda _: None)
    assert e.value.category == "registry"
    with pytest.raises(engine.EngineError) as e:
        engine.call({"mode": "plot"}, log=lambda _: None)
    assert e.value.category == "request" and e.value.message == "Unknown mode."


def test_time_limit_kills_the_process():
    with pytest.raises(engine.EngineError) as e:
        engine.call(request("run", grid()), timeout=0.2, log=lambda _: None)
    assert e.value.category == "timeout"


def test_engine_is_cohort_agnostic():
    words = ["ROS", "MAP", "apoe", "dcfdx", "msex", "individual_id", "fu_year", "study", "cogn_global", "amyloid"]
    exact = re.compile(r"\b(%s)\b" % "|".join(words))  # as the prototype's check ("map" is a derivation kind)
    any_case = re.compile(r"\b(radc|rosmap|projid)\b", re.I)
    for f in [*(QDIR / "r").glob("*.R"), *(QDIR / "questions").glob("*.py"), QDIR / "server.py"]:
        hits = [line for line in f.read_text().splitlines() if exact.search(line) or any_case.search(line)]
        assert not hits, (f.name, hits[:3])


# ---------------------------------------------------------------- registries
SHIPPED_REGISTRIES = sorted(p.name for p in (ROOT / "config" / "registries").glob("*.json"))


def test_only_the_toy_registry_is_shipped():
    # A cohort's own registry is its analysis plan: it lives with the site's data (e.g. Data/meta/registries/).
    assert SHIPPED_REGISTRIES == ["toy_v0.json"]


@pytest.mark.parametrize("name", SHIPPED_REGISTRIES)
def test_registries_follow_the_schema_and_load(name):
    jsonschema = pytest.importorskip("jsonschema")
    f = ROOT / "config" / "registries" / name
    jsonschema.validate(json.loads(f.read_text()), json.loads((QDIR / "registry" / "schema.json").read_text()))
    out = engine.call(request("canonical", [], registry=f))
    assert out["ok"] and out["results"] == []


@pytest.mark.parametrize("name", SHIPPED_REGISTRIES)
def test_shipped_registries_name_no_dated_data_files(name):
    reg = json.loads((ROOT / "config" / "registries" / name).read_text())
    assert not re.search(r"\d{8}", json.dumps(reg))
