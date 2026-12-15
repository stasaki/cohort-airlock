"""airlock-questions service and server: the tools, the release path, families and the ledger, the cache, the
ledger export and the caller's project, on the synthetic toy cohort (tests/questions/toy). The ledger's BH rules
are also tested without R."""

import copy
import importlib.util
import json
import os
import re
import shutil
import sqlite3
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

from airlock_core import IdGuard, caller  # noqa: E402
from questions import engine  # noqa: E402
from questions.ledger import Ledger, bh  # noqa: E402

PACKAGES = ["jsonlite", "openssl", "survival", "MASS", "lme4"]


def _r_ready() -> bool:
    if shutil.which("Rscript") is None:
        return False
    code = "q(status = !all(sapply(c(%s), requireNamespace, quietly = TRUE)))" % ",".join(f'"{p}"' for p in PACKAGES)
    return subprocess.run(["Rscript", "--vanilla", "-e", code], capture_output=True).returncode == 0


needs_r = pytest.mark.skipif(not _r_ready(), reason="R or its packages are missing")
Q1 = {"x": "e4", "y": "plaque_density"}
Q2 = {"x": "anxiety_score", "y": "infarct", "s": "sex"}
Q3 = {"x": "years_school", "y": "vessel_grade"}


# ---------------------------------------------------------------- BH and the family rules (no R)
def test_bh_matches_r_p_adjust():
    ps = [0.01, 0.04, 0.011, 0.5, 0.0001, 0.03, 0.9, 0.04]
    expected = [0.0293333, 0.0533333, 0.0293333, 0.5714286, 0.0008, 0.0533333, 0.9, 0.0533333]  # p.adjust(ps, "BH")
    assert [round(x, 7) for x in bh(ps)] == expected


def test_open_family_fdr_never_decreases(tmp_path):
    led = Ledger(tmp_path / "ledger.sqlite")
    led.create_family("p/f", "p", "", "open")
    for sid, p in [("a", 0.01), ("b", 0.04), ("c", 0.011)]:
        led.add_entry("p/f", sid, {}, "p", "h", [{}], [p], "yes")
    adjusted, n_tests = led.adjusted("p/f")
    seq = {e["spec_id"]: e["seq"] for e in led.entries("p/f")}
    # BH over all three would give a 0.0165; after b joined it was 0.02, and a reported fdr never decreases
    assert adjusted[(seq["a"], 0)] == pytest.approx(0.02) and n_tests == 3
    assert bh([0.01, 0.04, 0.011])[0] == pytest.approx(0.0165)


def test_declared_family_counts_questions_not_yet_asked(tmp_path):
    led = Ledger(tmp_path / "ledger.sqlite")
    assert led.create_family("p/d", "p", "plan", "declared", [("a", 1, {}), ("b", 3, {})])
    assert not led.create_family("p/d", "p", "", "open")
    led.add_entry("p/d", "a", {}, "p", "h", [{}], [0.01], "yes")
    adjusted, n_tests = led.adjusted("p/d")
    assert n_tests == 4 and list(adjusted.values()) == [pytest.approx(0.04)]  # BH over 0.01, 1, 1, 1
    assert not led.add_entry("p/d", "a", {}, "p", "h", [{}], [0.5], "yes")  # counts once


# ---------------------------------------------------------------- service on the toy cohort
@pytest.fixture
def env(monkeypatch, tmp_path):
    ids = tmp_path / "sample_ids.txt"
    ids.write_text("\n".join(f"T{i:04d}" for i in range(1, 401)) + "\n")  # the cohort's IDs are on the list
    monkeypatch.setenv("PRIVACY_PROFILE", "none")
    monkeypatch.setenv("SAMPLE_ID_FILE", str(ids))
    for var in ("QUESTIONS_MIN_CELL", "QUESTIONS_MIN_N", "ID_COLUMNS"):
        monkeypatch.delenv(var, raising=False)
    return SimpleNamespace(ids=ids, tmp=tmp_path, monkeypatch=monkeypatch)


def make_service(env, registry=TOY_REGISTRY, data=TOY, state="state", counter=None):
    from questions.service import Config, Service
    calls = counter if counter is not None else []

    def call(request, **kw):
        calls.append(request["mode"])
        return engine.call(request, **kw)
    cfg = Config(registry=Path(registry), data_root=Path(data).parent, source_dir=Path(data),
                 state_dir=env.tmp / state)
    return Service(cfg, IdGuard(env.ids), engine_call=call, log=lambda _: None)


@needs_r
def test_describe_registry_and_question(env):
    svc = make_service(env)
    reg = json.loads(svc.describe_registry())
    assert reg["cohort"]["id"] == "toy" and "exposure" in reg["variables"]["e4"]["roles"]
    assert set(reg["populations"]) == {"all", "north", "south"}
    d = json.loads(svc.describe_question("proj", {**Q2, "family": "f"}))
    assert d["support"] == {"n": "400", "n_obs": "400", "n_events": d["support"]["n_events"]}
    assert d["model"]["formula"].startswith("infarct ~ anxiety_score * sex_code") and d["cached"] is False
    assert "family" not in d  # not created yet
    svc.run_question("proj", {**Q2, "family": "f"})
    d = json.loads(svc.describe_question("proj", {**Q2, "family": "f"}))
    assert d["cached"] and d["family"] == {"id": "proj/f", "mode": "open", "questions": 1, "n_tests": 3,
                                           "asked": True}


@needs_r
def test_run_question_rows_family_and_repeat(env):
    calls = []
    svc = make_service(env, counter=calls)
    a = json.loads(svc.run_question("proj", {**Q1, "family": "f"}))
    assert a["family"] == "proj/f" and a["n_tests"] == 1 and not a["cached"] and not a["repeated"]
    row = a["rows"][0]
    assert row["released"] == "yes" and row["status"] == "ok" and re.fullmatch(r"-?\d\.\d{5}e[+-]\d+", row["effect"])
    assert row["n"] == "400" and row["fdr"] == row["p"] and row["spec_id"] == a["spec_id"]
    b = json.loads(svc.run_question("proj", {**Q2, "family": "f"}))
    assert b["n_tests"] == 4 and [r["stratum"] for r in b["rows"]] == ["F", "M", "M minus F"]
    runs = calls.count("run")
    again = json.loads(svc.run_question("proj", {**Q1, "family": "proj/f"}))
    assert again["repeated"] and again["n_tests"] == 4 and calls.count("run") == runs
    assert again["rows"][0]["fdr"] != row["fdr"]  # now corrected over the family of 4 tests


@needs_r
def test_families_are_named_and_owned_by_the_project(env):
    svc = make_service(env)
    from airlock_core.guard import UserError
    svc.run_question("proj", {**Q1, "family": "f"})
    for project, spec, message in [
        ("proj", Q1, "needs a family"),
        ("proj", {**Q1, "family": "other/f"}, "belongs to another project"),
        ("proj", {**Q1, "family": "bad name"}, "A family name"),
        ("intruder", {**Q1, "family": "proj/f"}, "belongs to another project"),
        ("proj", {**Q1, "family": "f", "formula": "y ~ x"}, "Unknown field"),
        ("proj", {"x": "e4", "y": "nope", "family": "f"}, "Unknown variable"),
    ]:
        with pytest.raises(UserError, match=message):
            svc.run_question(project, spec)
    with pytest.raises(UserError, match="belongs to another project"):
        svc.get_ledger("intruder", "proj/f")
    assert len(svc.ledger.entries("proj/f")) == 1


@needs_r
def test_cache_is_shared_across_families_and_logged(env):
    calls = []
    svc = make_service(env, counter=calls)
    svc.run_question("proj", {**Q1, "family": "f1"})
    runs = calls.count("run")
    out = json.loads(svc.run_question("proj", {**Q1, "family": "f2"}))
    assert out["cached"] and calls.count("run") == runs
    assert len(svc.ledger.entries("proj/f2")) == 1  # a cache hit is still a question of the family


@needs_r
def test_small_cells_are_withheld_with_the_reason_only(env):
    env.monkeypatch.setenv("QUESTIONS_MIN_CELL", "200")  # the toy e4 groups are 257 and 143
    svc = make_service(env)
    out = json.loads(svc.run_question("proj", {**Q1, "family": "f"}))
    row = out["rows"][0]
    assert row["released"] == "withheld" and row["status"] == "withheld" and row["status_detail"] == "cell below minimum"
    assert all(row[c] is None for c in ("n", "effect", "se", "p", "fdr", "ci_low", "population", "formula"))
    assert row["x"] == "e4" and row["y"] == "plaque_density"
    assert svc.ledger.entries("proj/f")[0]["released"] == "withheld"
    import csv, io
    (exported,) = csv.DictReader(io.StringIO(svc.get_ledger("proj", "f", "csv")))
    assert exported["released"] == "withheld" and exported["effect"] == exported["p"] == exported["n"] == ""


@needs_r
def test_ids_in_released_cells_are_withheld(env, tmp_path):
    reg = json.loads(TOY_REGISTRY.read_text())
    reg["modifiers"]["sex"]["reference"] = "T0007"  # a label that is a sample ID
    f = tmp_path / "toy_bad.json"
    f.write_text(json.dumps(reg))
    svc = make_service(env, registry=f)
    out = svc.run_question("proj", {"x": "e4", "y": "plaque_density", "s": "sex", "family": "f"})
    rows = json.loads(out)["rows"]
    assert {r["status_detail"] for r in rows} == {"ID-like content"} and "T0007" not in out
    assert all(p is not None for p in svc.ledger.entries("proj/f")[0]["p_full"])  # counted for BH, never shown


@needs_r
def test_declared_family(env):
    svc = make_service(env)
    from airlock_core.guard import UserError
    d = json.loads(svc.declare_family("proj", "plan", "two questions", [Q1, Q2]))
    assert d["family"] == "proj/plan" and d["n_tests"] == 4 and len(d["questions"]) == 2
    out = json.loads(svc.run_question("proj", {**Q1, "family": "plan"}))
    p = float(out["rows"][0]["p"])
    assert out["n_tests"] == 4 and float(out["rows"][0]["fdr"]) == pytest.approx(min(1.0, 4 * p), rel=1e-5)
    with pytest.raises(UserError, match="not among the questions declared"):
        svc.run_question("proj", {**Q3, "family": "plan"})
    with pytest.raises(UserError, match="exists already"):
        svc.declare_family("proj", "plan", "", [Q1])
    with pytest.raises(UserError, match="#2: Unknown variable"):
        svc.declare_family("proj", "plan2", "", [Q1, {"x": "nope", "y": "infarct"}])
    view = json.loads(svc.get_ledger("proj", "plan"))
    assert view["mode"] == "declared" and len(view["not_yet_asked"]) == 1


@needs_r
def test_changed_data_needs_a_new_family(env, tmp_path):
    data = tmp_path / "data" / "toy"
    shutil.copytree(TOY, data)
    calls = []
    svc = make_service(env, data=data, counter=calls)
    from airlock_core.guard import UserError
    svc.run_question("proj", {**Q1, "family": "f"})
    rewrite = f'saveRDS(readRDS("{data}/people.rds"), "{data}/people.rds", compress = "xz")'
    subprocess.run(["Rscript", "--vanilla", "-e", rewrite], check=True)  # same values, another file
    with pytest.raises(UserError, match="another version of the data"):
        svc.run_question("proj", {**Q1, "family": "f"})
    runs = calls.count("run")
    out = json.loads(svc.run_question("proj", {**Q1, "family": "f2"}))
    assert not out["cached"] and calls.count("run") == runs + 1


@needs_r
def test_ledger_export(env, tmp_path):
    svc = make_service(env)
    svc.run_question("proj", {**Q1, "family": "f"})
    svc.run_question("proj", {**Q2, "family": "f"})
    svc.run_question("other", {**Q1, "family": "g"})
    out = tmp_path / "results" / "ledger"
    report = svc.export_ledger("proj", out)
    assert report == ["proj/f: f.json, f.csv (2 questions)"] and sorted(p.name for p in out.iterdir()) == ["f.csv", "f.json"]
    view = json.loads((out / "f.json").read_text())
    assert view["n_tests"] == 4 and [len(e["rows"]) for e in view["entries"]] == [1, 3]
    assert len((out / "f.csv").read_text().splitlines()) == 1 + 4
    from airlock_core.guard import UserError
    with pytest.raises(UserError):
        svc.export_ledger("proj", out, ["other/g"])


@needs_r
def test_no_individual_level_data_at_rest(env):
    svc = make_service(env)
    for q in (Q1, Q2, Q3):
        svc.run_question("proj", {**q, "family": "f"})
    svc.describe_question("proj", {**Q3, "family": "f"})
    ids = re.compile(rb"T0\d{3}")
    for f in (env.tmp / "state").rglob("*"):
        if f.is_file():
            assert not ids.search(f.read_bytes()), f
    with sqlite3.connect(env.tmp / "state" / "ledger.sqlite") as db:
        cols = {t: [c[1] for c in db.execute(f"PRAGMA table_info({t})")] for t in ("families", "declared", "entries")}
    assert cols["entries"] == ["seq", "family", "spec_id", "canonical", "caller", "created_at", "data_hash", "rows",
                               "p_full", "released"]
    entry = svc.ledger.entries("proj/f")[0]
    assert set(entry["rows"][0]) <= set(__import__("questions.service").service.ROW_COLUMNS)


# ---------------------------------------------------------------- the MCP server (callers, run_checked, audit)
@pytest.fixture
def server(env, tmp_path):
    state = tmp_path / "srv"
    env.monkeypatch.setenv("QUESTIONS_REGISTRY", str(TOY_REGISTRY))
    env.monkeypatch.setenv("DATA_ROOT", str(TOY.parent))
    env.monkeypatch.setenv("QUESTIONS_SOURCE_DIR", str(TOY))
    env.monkeypatch.setenv("QUESTIONS_STATE_DIR", str(state))
    token = caller.add_project(state / "tokens", "proj")
    spec = importlib.util.spec_from_file_location("questions_server", QDIR / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.SERVICE._log = lambda _: None
    return SimpleNamespace(m=module, ctx=SimpleNamespace(headers={"authorization": f"Bearer {token}"}), state=state)


@needs_r
def test_server_tools_need_the_project_token(server):
    assert json.loads(server.m.describe_registry(SimpleNamespace(headers={})))["cohort"]["id"] == "toy"  # no token needed
    server.m.describe_registry(server.ctx)
    for ctx in (SimpleNamespace(headers={}), SimpleNamespace(headers={"authorization": "Bearer wrong"}),
                SimpleNamespace(headers=None)):
        assert server.m.run_question({**Q1, "family": "f"}, ctx).startswith("Error: This tool needs your project's token")
    out = json.loads(server.m.run_question({**Q1, "family": "f"}, server.ctx))
    assert out["family"] == "proj/f"
    assert json.loads(server.m.get_ledger(server.ctx))["families"][0]["id"] == "proj/f"
    assert server.m.get_ledger(server.ctx, "f", "csv").startswith("asked_at,x,")
    records = [json.loads(l) for l in (server.state / "logs" / "calls.jsonl").read_text().splitlines()]
    run = next(r for r in records if r["tool"] == "run_question" and r["status"] == "ok")
    assert run["caller"] == "proj" and run["spec_id"] == out["spec_id"] and run["released"] == "yes"
    assert [r["caller"] for r in records if r["tool"] == "describe_registry"] == [None, "proj"]


@needs_r
def test_server_withholds_output_with_ids(server, tmp_path):
    reg = json.loads(TOY_REGISTRY.read_text())
    reg["variables"]["e4"]["label"] = "e4 carrier (as in T0007)"  # not checked by check_rows (not a row cell)
    f = tmp_path / "toy_label.json"
    f.write_text(json.dumps(reg))
    from questions.registry import Registry
    server.m.SERVICE.registry = Registry(f)
    assert server.m.describe_registry(server.ctx).startswith("Error: output withheld")  # the final check


@pytest.mark.parametrize("env_change, message", [
    ({"QUESTIONS_REGISTRY": None}, "QUESTIONS_REGISTRY is not set"),
    ({"QUESTIONS_MIN_CELL": "5"}, "QUESTIONS_MIN_CELL=5 is below"),
    ({"PRIVACY_PROFILE": None}, "PRIVACY_PROFILE is not set"),
])
def test_server_refuses_to_start(tmp_path, env_change, message):
    e = {**os.environ, "PRIVACY_PROFILE": "none", "QUESTIONS_REGISTRY": str(TOY_REGISTRY), "DATA_ROOT": str(TOY.parent),
         "QUESTIONS_SOURCE_DIR": str(TOY), "QUESTIONS_STATE_DIR": str(tmp_path / "s"),
         "PYTHONPATH": f"{ROOT}{os.pathsep}{QDIR}"}
    for k, v in env_change.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v
    r = subprocess.run([sys.executable, str(QDIR / "server.py")], env=e, capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and f"Refusing to start: {message}" in r.stderr, r.stderr[-500:]
