"""Authorization at the stats tool boundary, independent of agent MCP preferences."""

import json
from types import SimpleNamespace

import pytest

import server
from airlock_core import caller


@pytest.mark.parametrize("tool,args", [
    ("list_formats", ()), ("list_files", ()), ("file_info", ("f",)),
    ("describe_file", ("f",)), ("value_counts", ("f", "x")), ("shape_counts", ("f",)),
    ("read_summary", ("p", "x")), ("read_doc", ()),
])
def test_stats_requires_live_interactive_grant(monkeypatch, tmp_path, tool, args):
    hashes = tmp_path / "tokens"
    monkeypatch.setattr(server, "STATS_TOKENS", caller.ProjectTokens(hashes))
    monkeypatch.setattr(server, "LOG_DIR", tmp_path)
    # Replace the release path so no format handlers need data. An unauthorized request must never reach it.
    monkeypatch.setattr(server, "run_checked", lambda *a, **kw: kw["extra"]["caller"])
    call = getattr(server, tool)
    ctx = SimpleNamespace(headers={})
    assert "interactive project token required" in call(*args, ctx=ctx)
    ctx.headers["authorization"] = "Bearer " + caller.add_project(tmp_path / "questions", "p")
    assert "interactive project token required" in call(*args, ctx=ctx)
    ctx.headers["authorization"] = "Bearer " + caller.add_project(hashes, "p")
    assert call(*args, ctx=ctx) == "p"
    caller.remove_project(hashes, "p")
    assert "interactive project token required" in call(*args, ctx=ctx)
    log = (tmp_path / "calls.jsonl").read_text()
    assert ctx.headers["authorization"] not in log
    assert [json.loads(line)["status"] for line in log.splitlines()] == ["blocked"] * 3
