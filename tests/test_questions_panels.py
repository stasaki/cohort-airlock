"""airlock-questions panels (wide person-level files such as an omics panel): single features as x or y, scans
over every feature, declared families run in one call, the ledger filters, and the checks on the panel file
(feature names that are sample IDs). On the synthetic toy cohort plus a synthetic panel written by the test."""

import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
QDIR = ROOT / "airlock-questions"
TOY = ROOT / "tests" / "questions" / "toy"
TOY_REGISTRY = ROOT / "config" / "registries" / "toy_v0.json"
sys.path.insert(0, str(QDIR))

from airlock_core import IdGuard  # noqa: E402
from questions import engine  # noqa: E402

PACKAGES = ["jsonlite", "openssl", "survival", "MASS", "lme4"]
RULES = {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160}
N_FEATURES = 30


def _r_ready() -> bool:
    if shutil.which("Rscript") is None:
        return False
    code = "q(status = !all(sapply(c(%s), requireNamespace, quietly = TRUE)))" % ",".join(f'"{p}"' for p in PACKAGES)
    return subprocess.run(["Rscript", "--vanilla", "-e", code], capture_output=True).returncode == 0


pytestmark = pytest.mark.skipif(not _r_ready(), reason="R or its packages are missing")

# F001 follows plaque density, F002 is higher in e4 carriers, F030 is measured in 40 people only; the rest is
# noise. 300 of the 400 toy participants have a row.
MAKE_PANEL = r"""
args <- commandArgs(trailingOnly = TRUE)
set.seed(7)
p <- readRDS(args[1])
keep <- sort(sample(nrow(p), 300))
p <- p[keep, ]
m <- matrix(rnorm(300 * %d), 300)
colnames(m) <- sprintf("F%%03d", seq_len(%d))
m[, "F001"] <- 0.8 * as.numeric(scale(p$plaque_density)) + rnorm(300, 0, .6)
m[, "F002"] <- m[, "F002"] + 1.0 * grepl("e4", p$apoe, fixed = TRUE)
m[-(1:40), "F030"] <- NA
out <- data.frame(pid = p$pid, m, check.names = FALSE)
if (length(args) > 2) names(out)[3] <- args[3]
write.csv(out, gzfile(args[2]), row.names = FALSE)
""" % (N_FEATURES, N_FEATURES)


def make_cohort(tmp: Path, rename: str | None = None) -> tuple[Path, Path]:
    data = tmp / "data"
    data.mkdir(parents=True, exist_ok=True)
    for f in ("people.rds", "visits.rds"):
        shutil.copy(TOY / f, data / f)
    script = tmp / "make_panel.R"
    script.write_text(MAKE_PANEL)
    subprocess.run(["Rscript", "--vanilla", str(script), str(data / "people.rds"), str(data / "prot.csv.gz"),
                    *([rename] if rename else [])], check=True, capture_output=True)
    reg = json.loads(TOY_REGISTRY.read_text())
    reg["panels"] = {"prot": {
        "label": "Synthetic protein panel", "file": "prot.csv.gz", "key": "pid", "features": "^F[0-9]{3}$",
        "contrast": "per unit",
        "outcome": {"model": "ols", "effect_scale": "difference",
                    "covariate_sets": {"default": ["sex_code", "age_entry", "site"], "minimal": ["site"]}}}}
    registry = tmp / "toy_panel.json"
    registry.write_text(json.dumps(reg, indent=1))
    return registry, data


@pytest.fixture(scope="module")
def cohort(tmp_path_factory):
    return make_cohort(tmp_path_factory.mktemp("panel"))


def call(mode, specs, cohort, **kw):
    registry, data = cohort
    sources = {"people": str(data / "people.rds"), "visits": str(data / "visits.rds"),
               "prot": str(data / "prot.csv.gz")}
    return engine.call({"mode": mode, "registry": str(registry), "source_files": sources, "specs": specs,
                        "rules": RULES, "key_names": ["sample_id"]}, **kw)


# ---------------------------------------------------------------- registry and questions
def test_registry_with_a_panel_follows_the_schema(cohort):
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(json.loads(cohort[0].read_text()), json.loads((QDIR / "registry" / "schema.json").read_text()))
    from questions.registry import Registry
    reg = Registry(cohort[0])
    assert reg.file_order() == ["people", "visits", "prot"] and "pid" in reg.source_keys()
    assert reg.describe()["panels"]["prot"]["as_outcome"]["model"] == "ols"


@pytest.mark.parametrize("spec, message", [
    ({"x": "nope:F001", "y": "plaque_density"}, "Unknown panel"),
    ({"x": "prot:G001", "y": "plaque_density"}, "Not a feature name"),
    ({"x": "prot:F001", "y": "prot:F002"}, "Only one of x and y"),
    ({"x": "prot:F001", "y": "plaque_density", "covariates": "nope"}, "Unknown covariate set"),
    ({"x": "e4", "y": "prot:F001", "covariates": "nope"}, "Unknown covariate set"),
])
def test_invalid_panel_questions(cohort, spec, message):
    r = call("canonical", [spec], cohort)["results"][0]
    assert not r["ok"] and message in r["message"]


def test_feature_as_exposure_and_as_outcome(cohort):
    r = call("run", [{"x": "prot:F001", "y": "plaque_density"}, {"x": "e4", "y": "prot:F002"},
                     {"x": "prot:F003", "y": "memory_z_slope"}, {"x": "prot:F001", "y": "plaque_density", "s": "sex"}],
             cohort)["results"]
    a, b, c, d = (x["rows"] for x in r)
    assert a[0]["x"] == "prot:F001" and a[0]["n"] == 300 and a[0]["effect"] > 0 and a[0]["p"] < 1e-10
    assert a[0]["x_source"] == "Synthetic protein panel" and a[0]["formula"].startswith("plaque_density ~ F001")
    assert b[0]["y"] == "prot:F002" and b[0]["effect"] > 0 and b[0]["p"] < 1e-6 and b[0]["model_type"] == "ols"
    assert b[0]["covariates"] == "sex_code;age_entry;site"
    assert c[0]["status"] == "ok" and c[0]["model_type"] == "lmm_slope" and c[0]["n"] <= 300
    assert [row["stratum"] for row in d] == ["F", "M", "M minus F"]
    assert r[0]["cell_hits"] == {"n_exact": 0, "n_token": 0, "n_substring": 0, "n_name": 0}


def test_unknown_feature_is_an_invalid_question(cohort):
    r = call("run", [{"x": "prot:F999", "y": "plaque_density"}], cohort)["results"][0]
    assert not r["ok"] and r["error_class"] == "invalid_spec" and "no feature F999" in r["message"]


def test_scan_has_one_part_per_feature(cohort):
    out = call("run", [{"x": "prot:*", "y": "plaque_density"}], cohort)
    parts = out["results"][0]["parts"]
    assert [p["feature"] for p in parts] == [f"F{i:03d}" for i in range(1, N_FEATURES + 1)]
    first = parts[0]["rows"][0]
    assert first["x"] == "prot:F001" and first["p"] < 1e-10
    assert parts[-1]["rows"][0]["status"] == "insufficient_data"  # F030: 40 people
    support = call("support", [{"x": "prot:*", "y": "plaque_density"}], cohort)["results"][0]
    assert support["scan"] == {"n_features": N_FEATURES, "n_min": 40, "n_max": 300}


def test_panel_data_is_in_the_data_hash(cohort, tmp_path):
    without = call("canonical", [], cohort)  # canonical reads no data
    assert without["results"] == []
    a = call("support", [{"x": "prot:F001", "y": "plaque_density"}], cohort)["data_hash"]
    assert len(a.split(";")) == 3


def test_panel_with_sample_ids_as_column_names_is_refused(tmp_path):
    cohort = make_cohort(tmp_path, rename="T0007")  # a transposed file: samples as columns
    with pytest.raises(engine.EngineError) as e:
        call("support", [{"x": "prot:F001", "y": "plaque_density"}], cohort, log=lambda _: None)
    assert e.value.category == "data" and e.value.message is None


def test_scan_ids_parts_counts_as_scan_ids():
    script = f"""
    source("{QDIR / 'r' / 'release.R'}")
    a <- data.frame(x = c("p:F1", "p:F1"), detail = c("as in T0007", NA), v = c(1.5, 2))
    b <- data.frame(x = "p:F2", detail = "T0007", v = 3)
    c <- data.frame(x = "p:F3", detail = "pid here", v = NA)
    ids <- c("T0007", "T0008")
    parts <- scan_ids_parts(list(a, b, c), ids, "pid")
    one <- lapply(list(a, b, c), scan_ids, ids = ids, keys = "pid")
    stopifnot(identical(lapply(parts, unlist), lapply(one, unlist)))
    stopifnot(parts[[2]]$n_exact == 1, parts[[1]]$n_token == 1, parts[[3]]$n_name == 1)
    """
    r = subprocess.run(["Rscript", "--vanilla", "-e", script], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- service and server
@pytest.fixture
def svc(monkeypatch, tmp_path, cohort):
    ids = tmp_path / "sample_ids.txt"
    ids.write_text("\n".join(f"T{i:04d}" for i in range(1, 401)) + "\n")
    monkeypatch.setenv("PRIVACY_PROFILE", "none")
    monkeypatch.setenv("SAMPLE_ID_FILE", str(ids))
    for var in ("QUESTIONS_MIN_CELL", "QUESTIONS_MIN_N", "ID_COLUMNS"):
        monkeypatch.delenv(var, raising=False)
    from questions.service import Config, Service
    registry, data = cohort
    cfg = Config(registry=registry, data_root=data.parent, source_dir=data, state_dir=tmp_path / "state")
    return Service(cfg, IdGuard(ids), log=lambda _: None)


def test_run_scan_summary_and_family(svc):
    from airlock_core.guard import UserError
    out = json.loads(svc.run_scan("proj", {"x": "prot:*", "y": "plaque_density", "family": "scan"}, top=5))
    assert out["family"] == "proj/scan" and out["n_tests"] == N_FEATURES - 1  # F030 has no p value
    assert out["features"] == N_FEATURES and out["status"]["ok"] == N_FEATURES - 1
    assert sum(out["status"].values()) == N_FEATURES  # F030 (40 people): insufficient or withheld
    assert len(out["top"]) == 5 and out["top"][0]["x"] == "prot:F001"
    hits = {(h["estimand"], h["stratum"]): h for h in out["fdr_below_0.05"]}
    assert hits[("pooled", None)]["positive"] >= 1
    again = json.loads(svc.run_scan("proj", {"x": "prot:*", "y": "plaque_density", "family": "scan"}))
    assert again["repeated"] and again["n_tests"] == out["n_tests"]
    with pytest.raises(UserError, match="use run_scan"):
        svc.run_question("proj", {"x": "prot:*", "y": "plaque_density", "family": "f"})
    with pytest.raises(UserError, match="whole panel"):
        svc.run_scan("proj", {"x": "prot:F001", "y": "plaque_density", "family": "f"})
    with pytest.raises(UserError, match="top is a number"):
        svc.run_scan("proj", {"x": "prot:*", "y": "plaque_density", "family": "scan"}, top=500)
    # the ledger has every row; the filters cut it down
    full = json.loads(svc.get_ledger("proj", "scan"))
    assert sum(len(e["rows"]) for e in full["entries"]) == N_FEATURES
    best = json.loads(svc.get_ledger("proj", "scan", top=3, columns="compact"))
    rows = [r for e in best["entries"] for r in e["rows"]]
    assert len(rows) == 3 and set(rows[0]) == {"x", "y", "s", "estimand", "stratum", "n", "effect", "se", "p",
                                                  "fdr", "status", "released"}
    strong = svc.get_ledger("proj", "scan", "csv", fdr_below=0.05, columns="compact")
    assert strong.startswith("asked_at,x,y,") and "prot:F001" in strong and "prot:F030" not in strong
    data = json.loads(svc.describe_question("proj", {"x": "prot:*", "y": "plaque_density", "family": "scan"}))
    assert data["support"] == {"n_features": str(N_FEATURES), "n_min": "40", "n_max": "300"}
    assert data["cached"] and data["family"]["asked"]


def test_declared_features_and_run_family(svc):
    from airlock_core.guard import UserError
    specs = [{"x": "prot:F001", "y": "plaque_density"}, {"x": "prot:F004", "y": "plaque_density"},
             {"x": "e4", "y": "prot:F002"}, {"x": "e4", "y": "prot:*", "covariates": "minimal"}]
    d = json.loads(svc.declare_family("proj", "chosen", "three proteins and an e4 scan", specs))
    assert d["n_tests"] == 3 + N_FEATURES
    out = json.loads(svc.run_family("proj", "chosen"))
    assert out["ran"] == 4 and out["already_run"] == 0 and out["errors"] == []
    first = out["questions"][0]
    assert first["x"] == "prot:F001" and first["rows"][0]["status"] == "ok" and first["rows"][0]["fdr"] is not None
    scan = out["questions"][3]
    assert scan["scan"]["features"] == N_FEATURES and len(scan["scan"]["top"]) == 5
    assert {r["y"] for r in scan["scan"]["top"][:2]} == {"prot:F001", "prot:F002"}  # F001 follows plaque (e4)
    assert out["n_tests"] == 3 + N_FEATURES - 1  # F030 (40 people) gave no p value
    assert json.loads(svc.run_family("proj", "chosen"))["ran"] == 0
    with pytest.raises(UserError, match="not among the questions declared"):
        svc.run_question("proj", {"x": "prot:F005", "y": "plaque_density", "family": "chosen"})
    svc.run_question("proj", {"x": "e4", "y": "plaque_density", "family": "open"})
    with pytest.raises(UserError, match="open family"):
        svc.run_family("proj", "open")


def test_families_declared_before_questions_were_stored(svc):
    from airlock_core.guard import UserError
    svc.ledger.create_family("proj/old", "proj", "", "declared", [("abc", 1, {})])  # no question kept
    with pytest.raises(UserError, match="declared before run_family"):
        svc.run_family("proj", "old")


def test_server_has_the_new_tools(monkeypatch, tmp_path, cohort):
    registry, data = cohort
    state = tmp_path / "state"
    ids = tmp_path / "ids.txt"
    ids.write_text("\n".join(f"T{i:04d}" for i in range(1, 401)) + "\n")
    for k, v in {"PRIVACY_PROFILE": "none", "SAMPLE_ID_FILE": str(ids), "QUESTIONS_REGISTRY": str(registry),
                 "DATA_ROOT": str(data.parent), "QUESTIONS_SOURCE_DIR": str(data),
                 "QUESTIONS_STATE_DIR": str(state)}.items():
        monkeypatch.setenv(k, v)
    from airlock_core import caller
    token = caller.add_project(state / "tokens", "proj")
    import importlib.util
    spec = importlib.util.spec_from_file_location("questions_server_panels", QDIR / "server.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.SERVICE._log = lambda _: None
    ctx = SimpleNamespace(headers={"authorization": f"Bearer {token}"})
    out = json.loads(m.run_scan({"x": "prot:*", "y": "plaque_density", "family": "s"}, ctx, top=3))
    assert out["features"] == N_FEATURES and len(out["top"]) == 3
    assert m.get_ledger(ctx, "s", "csv", fdr_below=0.05, columns="compact").startswith("asked_at,x,")
    assert json.loads(m.describe_variable("e4", ctx))["n"] == 400
    assert json.loads(m.describe_panel("prot", ctx, "south"))["n_features"] == N_FEATURES
    assert m.describe_variable("e4", SimpleNamespace(headers={})).startswith("Error: This tool needs your project")


# ---------------------------------------------------------------- describe_variable and describe_panel
def test_describe_variables_of_each_kind(svc):
    e4 = json.loads(svc.describe_variable("proj", "e4"))
    assert e4["n_population"] == 400 and e4["n"] == 400 and e4["type"] == "binary"
    assert [x["level"] for x in e4["levels"]] == ["0 (e2/e2 / e2/e3 / e3/e3)", "1 (e2/e4 / e3/e4 / e4/e4)"]
    assert all(isinstance(x["n"], int) for x in e4["levels"])
    anx = json.loads(svc.describe_variable("proj", "anxiety_score", "north"))
    assert anx["population"] and anx["n_population"] == 200 and set(anx["distribution"]) == \
        {"n", "mean", "sd", "p5", "p25", "p50", "p75", "p95"}  # no minimum or maximum
    slope = json.loads(svc.describe_variable("proj", "memory_z_slope"))
    assert slope["n"] == 400 and slope["followup_years"]["p50"] and slope["visits_per_person"]["n"] == 400
    dem = json.loads(svc.describe_variable("proj", "incident_dementia"))
    assert isinstance(dem["n_events"], int) and dem["n_at_risk"] < 400
    feature = json.loads(svc.describe_variable("proj", "prot:F030"))
    assert feature["n"] == 40 and feature["distribution"] == {"withheld": "fewer than 50 values"}
    panel = json.loads(svc.describe_panel("proj", "prot"))
    assert panel["n_features"] == N_FEATURES and panel["n_measured"] == 300
    assert panel["people_per_feature"]["p5"] and 0 < float(panel["missing_fraction"]) < 0.05


def test_describe_hides_small_levels_and_top_codes_ages(svc, monkeypatch):
    from airlock_core.guard import UserError
    grade = json.loads(svc.describe_variable("proj", "vessel_grade", "north"))
    assert all(isinstance(x["n"], int) for x in grade["levels"])  # about 50 per grade
    monkeypatch.setenv("QUESTIONS_MIN_CELL", "60")  # now every grade in the north is small
    grade = json.loads(svc.describe_variable("proj", "vessel_grade", "north"))
    assert {x["n"] for x in grade["levels"]} == {"<60"}
    monkeypatch.setenv("QUESTIONS_MIN_CELL", "10")
    death = json.loads(svc.describe_variable("proj", "age_at_death"))
    assert death["distribution"]["p95"] == "90+" or float(death["distribution"]["p95"]) <= 89
    for bad, message in [("nope", "Unknown variable"), ("prot:*", "describe_panel"), ("prot:F999", "no feature")]:
        with pytest.raises(UserError, match=message):
            svc.describe_variable("proj", bad)
    with pytest.raises(UserError, match="Unknown population"):
        svc.describe_variable("proj", "e4", "east")
    with pytest.raises(UserError, match="Unknown panel"):
        svc.describe_panel("proj", "nope")


def test_one_small_level_takes_a_second_one_with_it(svc, monkeypatch):
    import questions.service as service
    real = svc._engine

    def fake(mode, specs, rules=None, **kw):
        if mode != "describe":
            return real(mode, specs, rules, **kw)
        return {"results": [{"ok": True, "population": "All", "n_population": 400, "kind": "levels", "n": 400,
                             "n_missing": 0, "levels": [{"level": "a", "n": 3}, {"level": "b", "n": 150},
                                                        {"level": "c", "n": 247}]}]}
    monkeypatch.setattr(svc, "_engine", fake)
    out = json.loads(svc.describe_variable("proj", "e4"))
    assert [x["n"] for x in out["levels"]] == ["<10", "hidden (so that a small level cannot be worked out)", 247]
    assert service  # imported for the monkeypatch target's module
