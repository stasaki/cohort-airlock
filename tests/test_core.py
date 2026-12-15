"""airlock_core/: the public API, the final check (run_checked), the audit log, settings, and standard library only."""

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

import airlock_core
from airlock_core import AuditLog, IdGuard, UserError, run_checked, settings, sig, small

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(__file__).resolve().parent / "data"


def test_core_uses_only_the_standard_library():
    for f in (ROOT / "airlock_core").glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
            for name in names:
                top = name.split(".")[0]
                assert top == "airlock_core" or top in sys.stdlib_module_names, f"{f.name} imports {name}"


def test_public_api():
    for name in airlock_core.__all__:
        assert hasattr(airlock_core, name), name


def test_cells():
    assert sig(0.000123456) == "0.0001235" and sig(float("nan")) == "NA" and sig("x") == "NA"
    assert small(3, 5) == "<5" and small(5, 5) == "5"


@pytest.fixture
def guard():
    g = IdGuard(DATA / "dummy_sample_ids.txt")
    g.ensure()
    return g


def records(log_dir):
    return [json.loads(line) for line in (log_dir / "calls.jsonl").read_text().splitlines()]


def test_run_checked_returns_and_logs(guard, tmp_path):
    out = run_checked("t", {"a": 1}, lambda: "n=40", guard=guard, audit=AuditLog(tmp_path))
    assert out == "n=40"
    assert records(tmp_path)[-1] | {"time": None} == {"time": None, "tool": "t", "args": {"a": 1}, "status": "ok",
                                                      "chars": 4, "result": "n=40"}


def test_run_checked_withholds_ids(guard, tmp_path):
    out = run_checked("t", {}, lambda: "top: GTX-0003=1", guard=guard, audit=AuditLog(tmp_path))
    assert out == airlock_core.WITHHELD and "GTX" not in out
    assert records(tmp_path)[-1]["status"] == "blocked"


def test_run_checked_errors_are_safe(guard, tmp_path):
    def user_error():
        raise UserError("No such column.")

    def other_error():
        raise KeyError("GTX-0004 value 93")
    assert run_checked("t", {}, user_error, guard=guard, audit=AuditLog(tmp_path)) == "Error: No such column."
    out = run_checked("t", {}, other_error, guard=guard, audit=AuditLog(tmp_path))
    assert out.startswith("Error (KeyError)") and "GTX" not in out and "93" not in out
    assert "GTX-0004" in records(tmp_path)[-1]["result"]   # the full message stays in the log


def test_run_checked_stops_without_the_id_list(tmp_path):
    out = run_checked("t", {}, lambda: "n=40", guard=IdGuard(tmp_path / "missing.txt"), audit=AuditLog(tmp_path))
    assert out.startswith("Error: Sample ID list not found")


def test_run_checked_truncates(guard, tmp_path):
    out = run_checked("t", {}, lambda: "x" * 100, guard=guard, audit=AuditLog(tmp_path), max_chars=10)
    assert out.startswith("x" * 10) and "truncated" in out


def test_settings_sample_id_file(monkeypatch):
    monkeypatch.delenv("SAMPLE_ID_FILE", raising=False)
    monkeypatch.delenv("DATA_ROOT", raising=False)
    assert settings.sample_id_file() == Path("/data/meta/sample_ids.txt")
    monkeypatch.setenv("DATA_ROOT", "/srv/data")
    assert settings.sample_id_file() == Path("/srv/data/meta/sample_ids.txt")
    monkeypatch.setenv("SAMPLE_ID_FILE", "/x/ids.txt")
    assert settings.sample_id_file() == Path("/x/ids.txt")


def test_settings_id_columns(monkeypatch):
    monkeypatch.setenv("ID_COLUMNS", "projid, Sample_ID,")
    assert settings.id_columns() == {"projid", "sample_id"}


@pytest.mark.parametrize("cmd", [["-m", "airlock_core.pseudo_ids"], ["airlock_core/pseudo_ids.py"]])
def test_pseudo_ids_cli_runs_as_module_and_as_file(cmd):
    r = subprocess.run([sys.executable, *cmd, "--help"], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0 and "assign" in r.stdout


def test_old_runner_imports_still_work():
    """lab.sh run puts both the repository root and airlock_core/ on PYTHONPATH, for scripts written before the move."""
    code = "from pseudo_ids import PseudoIdMap; from airlock_core.pseudo_ids import PseudoIdMap as P; print('ok')"
    env = {"PYTHONPATH": f"{ROOT}:{ROOT / 'airlock_core'}"}
    r = subprocess.run([sys.executable, "-c", code], cwd="/", capture_output=True, text=True, env=env)
    assert r.stdout.strip() == "ok", r.stderr
