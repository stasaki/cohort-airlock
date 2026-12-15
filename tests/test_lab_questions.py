"""runner/lab.sh and airlock-questions, with a stand-in podman: project tokens (enable/disable), the MCP
configurations, the token reaching only that project's agent containers, and the Codex settings that keep the
token out of the agents' project HOME (no shell snapshots, not in the commands Codex runs)."""

import json
import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "runner" / "lab.sh"
TOKEN = "tok-not-a-real-token-123"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("python3") is None,
                                reason="needs bash and python3")

PODMAN = f"""#!/usr/bin/env bash
echo "PODMAN $*" >> "$SMOKE_LOG"
[[ -n ${{AIRLOCK_QUESTIONS_TOKEN:-}} ]] && echo "ENV AIRLOCK_QUESTIONS_TOKEN is set" >> "$SMOKE_LOG"
case "$1 $2" in
  "image exists"|"network exists") exit 0 ;;
  "container exists") [[ "$3" == airlock-stats && -n ${{STATS_VERSION:-}} ]]; exit $? ;;
  "container inspect")
    if [[ "$*" == *State.Running* ]]; then echo true; else echo "${{STATS_VERSION:-}}"; fi ;;
  "image inspect") echo "${{IMAGE_VERSION:-project-v1/minimum-v1}}" ;;
  "ps "*) echo "${{RUNNING:-}}" ;;

esac
[[ "$*" == *"airlock_core.caller add"* ]] && echo "{TOKEN}"
exit 0
"""


@pytest.fixture
def lab(tmp_path):
    for d in ("Data/meta", "Projects", "Resource", "state", "bin"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "bin" / "podman").write_text(PODMAN)
    (tmp_path / "bin" / "podman").chmod(0o755)
    (tmp_path / "bin" / "sleep").write_text("#!/bin/sh\nexit 0\n")
    (tmp_path / "bin" / "sleep").chmod(0o755)
    env_file = tmp_path / "site.env"
    env_file.write_text(f"DATA_DIR={tmp_path}/Data\nPROJECTS_DIR={tmp_path}/Projects\nRESOURCE_DIR={tmp_path}/Resource\n"
                        f"LAB_STATE_DIR={tmp_path}/state\nPRIVACY_PROFILE=none\n"
                        "QUESTIONS_REGISTRY=/app/registries/toy_v0.json\n")
    env = {**os.environ, "LAB_ENV": str(env_file), "SMOKE_LOG": str(tmp_path / "podman.log"),
           "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}
    env.pop("AIRLOCK_QUESTIONS_TOKEN", None)

    def run(*args, **extra):
        r = subprocess.run(["bash", str(LAB), *args], env={**env, **extra}, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        return r
    run.root = tmp_path
    run.home = tmp_path / "state" / "agent-homes" / "p1" / "autonomous"
    run.log = tmp_path / "podman.log"
    return run


def codex(lab) -> dict:
    return tomllib.loads((lab.home / ".codex" / "config.toml").read_text())


def test_enable_and_disable(lab):
    assert lab("new", "p1").returncode == 0 and lab("new", "p2").returncode == 0
    r = lab("questions", "enable", "p1")
    assert r.returncode == 0, r.stderr
    token_file = lab.root / "state" / "questions-tokens" / "p1"
    assert token_file.read_text().strip() == TOKEN and oct(token_file.stat().st_mode & 0o777) == "0o600"
    mcp = json.loads((lab.root / "Projects" / "p1" / ".mcp.json").read_text())["mcpServers"]
    assert mcp["questions"]["headers"] == {"Authorization": "Bearer ${AIRLOCK_QUESTIONS_TOKEN}"}
    assert "questions" not in json.loads((lab.root / "Projects" / "p2" / ".mcp.json").read_text())["mcpServers"]
    for f in [*(lab.root / "Projects").rglob("*"), *lab.home.rglob("*")]:
        assert not (f.is_file() and TOKEN in f.read_text(errors="ignore")), f
    assert "questions" in json.loads((lab.home / ".claude" / "settings.json").read_text())["enabledMcpjsonServers"]
    assert codex(lab)["mcp_servers"]["questions"]["bearer_token_env_var"] == "AIRLOCK_QUESTIONS_TOKEN"
    # agy does not expand the variable in headers: no questions server for it
    assert "questions" not in json.loads((lab.home / ".gemini" / "config" / "mcp_config.json").read_text())["mcpServers"]
    r = lab("questions", "disable", "p1")
    assert r.returncode == 0, r.stderr
    assert not token_file.exists()
    assert "questions" not in json.loads((lab.root / "Projects" / "p1" / ".mcp.json").read_text())["mcpServers"]


def test_token_reaches_only_its_projects_agents_from_the_environment(lab):
    lab("new", "p1"), lab("new", "p2"), lab("questions", "enable", "p1")
    lab.log.write_text("")
    lab("claude", "p1")
    log = lab.log.read_text()
    run = next(line for line in log.splitlines() if line.startswith("PODMAN run"))
    assert "-e AIRLOCK_QUESTIONS_TOKEN " in run and TOKEN not in log  # the value is never on the command line
    assert "-e ENABLE_CLAUDEAI_MCP_SERVERS=false" in run  # no claude.ai connectors in the lab
    assert "ENV AIRLOCK_QUESTIONS_TOKEN is set" in log
    lab.log.write_text("")
    lab("claude", "p2")
    log = lab.log.read_text()
    run = next(line for line in log.splitlines() if line.startswith("PODMAN run"))
    assert "AIRLOCK_QUESTIONS_TOKEN" not in log and "--add-host airlock-questions:" in run


def test_codex_settings_keep_the_token_out_of_the_shared_home(lab):
    lab("new", "p1"), lab("questions", "enable", "p1")
    cfg = codex(lab)
    assert cfg["features"]["shell_snapshot"] is False
    assert cfg["shell_environment_policy"]["exclude"] == ["AIRLOCK_QUESTIONS_TOKEN"]
    lab("new", "p1")  # agent_home again: nothing is added twice
    text = (lab.home / ".codex" / "config.toml").read_text()
    assert text.count("[features]") == 1 and text.count("shell_snapshot") == 1
    assert text.count("[shell_environment_policy]") == 1 and text.count("[mcp_servers.questions]") == 1


def test_codex_settings_are_merged_into_an_existing_config(lab):
    (lab.home / ".codex").mkdir(parents=True)
    (lab.home / ".codex" / "config.toml").write_text(
        'model = "gpt-x"\n\n[features]\nshell_snapshot = true\nweb_search = true\n\n'
        '[shell_environment_policy]\ninherit = "all"\nexclude = ["AWS_*", "OTHER"]\n\n'
        '[mcp_servers.stats]\nurl = "http://airlock-stats:8000/mcp"\n')
    lab("new", "p1"), lab("questions", "enable", "p1")
    cfg = codex(lab)
    assert cfg["model"] == "gpt-x" and cfg["features"] == {"shell_snapshot": False, "web_search": True}
    assert cfg["shell_environment_policy"] == {"inherit": "all", "exclude": ["AWS_*", "OTHER", "AIRLOCK_QUESTIONS_TOKEN"]}
    assert set(cfg["mcp_servers"]) == {"questions"}


def test_snapshots_holding_a_token_are_removed(lab):
    lab("new", "p1"), lab("questions", "enable", "p1")
    snap = lab.home / ".codex" / "shell_snapshots" / "abc.sh"
    snap.parent.mkdir(parents=True)
    snap.write_text(f"export PATH=/usr/bin\nexport AIRLOCK_QUESTIONS_TOKEN={TOKEN}\n")
    other = lab.home / ".codex" / "sessions" / "s.jsonl"
    other.parent.mkdir(parents=True)
    other.write_text(f'{{"out": "AIRLOCK_QUESTIONS_TOKEN={TOKEN}"}}\n')
    clean = lab.home / ".codex" / "shell_snapshots" / "def.sh"
    clean.write_text("export PATH=/usr/bin\n")
    r = lab("new", "p1")
    assert not snap.exists() and clean.exists() and other.exists()
    assert "removed" in r.stderr and f"warning: {other}" in r.stderr


def test_an_earlier_agy_questions_entry_is_removed(lab):
    lab("new", "p1"), lab("questions", "enable", "p1")
    f = lab.home / ".gemini" / "config" / "mcp_config.json"
    cfg = json.loads(f.read_text())
    cfg["mcpServers"]["questions"] = {"serverUrl": "http://airlock-questions:8000/mcp"}
    f.write_text(json.dumps(cfg))
    lab("new", "p1")
    assert not json.loads(f.read_text())["mcpServers"]


def test_default_and_legacy_are_autonomous_even_if_project_config_says_otherwise(lab):
    assert lab("new", "p1").returncode == 0
    (lab.root / "Projects/legacy").mkdir()
    for name in ("p1", "legacy"):
        project = lab.root / "Projects" / name
        (project / "mode").write_text("interactive")
        (project / ".mcp.json").write_text('{"mcpServers":{"stats":{}}}')
        assert lab("mode", name).stdout.strip() == "autonomous"
        for cmd in (("run", name, "--raw", "--", "ls"), ("run", name, "--", "ls"),
                    ("export", name), ("rstudio", name, "--data")):
            r = lab(*cmd)
            assert r.returncode and "requires interactive" in r.stderr, r.stderr
        for tool in ("claude", "codex", "agy"):
            lab.log.write_text("")
            r = lab(tool, name, STATS_VERSION="project-v1/minimum-v1")
            assert r.returncode == 0, r.stderr
            line = next(x for x in lab.log.read_text().splitlines() if x.startswith("PODMAN run"))
            assert f"--network lab-{name}-egress,airlock-questions-net " in line
            assert f"agent-homes/{name}/autonomous:/agent-home" in line
            for denied in ("AIRLOCK_STATS_TOKEN", "airlock-stats", "/projects:ro", "/data:", "podman.sock",
                           "state/modes", "stats-tokens", "stats-access", "runner:"):
                assert denied not in line
            assert "stats" not in json.loads((project / ".mcp.json").read_text())["mcpServers"]


def test_interactive_grant_and_revocation(lab):
    from airlock_core.caller import ProjectTokens
    assert lab("new", "p1", "--interactive").returncode == 0
    assert lab("mode", "p1").stdout.strip() == "interactive"
    assert lab("questions", "enable", "p1").returncode == 0
    stats = ProjectTokens(lab.root / "state/stats-access/tokens")
    token = (lab.root / "state/stats-tokens/p1").read_text().strip()
    assert stats.project("Bearer " + token) == "p1"
    mcp = lab.root / "Projects/p1/.mcp.json"
    assert token not in mcp.read_text()
    assert json.loads(mcp.read_text())["mcpServers"]["stats"]["headers"]["Authorization"] == "Bearer ${AIRLOCK_STATS_TOKEN}"
    assert lab("claude", "p1", STATS_VERSION="project-v1/minimum-v1").returncode == 0
    assert token not in lab.log.read_text()
    line = next(x for x in lab.log.read_text().splitlines() if "lab-p1-claude " in x)
    assert "agent-homes/p1/interactive:/agent-home" in line
    assert "lab-p1-egress,airlock-questions-net,airlock-net " in line
    assert "-e AIRLOCK_STATS_TOKEN" in line
    assert lab("run", "p1", "--raw", "--", "ls").returncode == 0
    assert lab("mode", "p1", "--autonomous").returncode == 0
    assert stats.project("Bearer " + token) is None
    assert not (lab.root / "state/stats-tokens/p1").exists()
    assert set(json.loads(mcp.read_text())["mcpServers"]) == {"questions"}
    assert lab("run", "p1", "--", "ls").returncode
    assert lab("new", "p1", "--interactive").returncode
    assert lab("mode", "p1", "--interactive").returncode == 0
    assert stats.project("Bearer " + token) is None
    history = lab("mode", "p1", "--history").stdout
    assert token not in history
    changes = [json.loads(x) for x in history.splitlines()]
    assert [(e["from"], e["to"]) for e in changes] == [
        (None, "interactive"), ("interactive", "autonomous"), ("autonomous", "interactive")]
    assert all(e["uid"] == os.getuid() and e["time"] and e["user"] and e["project"] == "p1" for e in changes)


def test_fail_closed(lab):
    assert lab("new", "p1", "--typo").returncode
    assert lab("new", "p1").returncode == 0
    assert lab("mode", "p1", "--interactive", RUNNING="lab-p1-claude-2").returncode
    assert lab("mode", "p1").stdout.strip() == "autonomous"
    assert lab("codex", "p1", STATS_VERSION="legacy").returncode
    assert lab("codex", "p1", QUESTIONS_NET="airlock-net").returncode
    (lab.root / "state/modes/p1.jsonl").write_text("unexpected")
    for args in (("mode", "p1"), ("claude", "p1"), ("run", "p1", "--", "ls")):
        assert lab(*args).returncode


def test_stale_settings_and_links_cannot_write_policy(lab):
    assert lab("new", "p1").returncode == 0
    policy = lab.root / "state/modes/p1.jsonl"
    old = policy.read_bytes()
    config = lab.root / "Projects/p1/.mcp.json"
    config.unlink()
    config.symlink_to(policy)
    assert lab("claude", "p1").returncode
    assert policy.read_bytes() == old
    assert lab("mode", "p1").stdout.strip() == "autonomous"
    assert lab("mode", "p1", "--interactive").returncode
    assert policy.read_bytes() == old
    assert lab("mode", "p1").stdout.strip() == "autonomous"


def test_live_session_lock_and_coexisting_projects(lab):
    import fcntl
    assert lab("new", "p1", "--interactive").returncode == 0
    assert lab("new", "p2", "--interactive").returncode == 0
    with (lab.root / "state/modes/p1.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        assert lab("mode", "p1", "--autonomous").returncode
        assert lab("mode", "p2", "--autonomous").returncode == 0
        assert lab("mode", "p1").stdout.strip() == "interactive"
    secret = lab.root / "state/stats-tokens/p1"
    assert lab("claude", "p2", "--secret", f"stats={secret}").returncode
    assert lab("mode", "p1", "--autonomous").returncode == 0
    assert not secret.exists()


def test_agent_holds_policy_lock_during_container_start(lab):
    assert lab("new", "p1").returncode == 0
    podman = lab.root / "bin/podman"
    probe = f"""
if [[ $1 == run ]]; then
    bash "{LAB}" mode p1 --interactive && exit 1
    exit 0
fi
"""
    podman.write_text(PODMAN.replace('case "$1 $2" in', probe + 'case "$1 $2" in'))
    r = lab("claude", "p1")
    assert r.returncode == 0 and "p1 is busy" in r.stderr, r.stderr
    assert lab("mode", "p1").stdout.strip() == "autonomous"


def test_service_networks_and_auth_mount(lab):
    assert lab("questions", "up").returncode == 0
    assert lab("stats", "up", STATS_MIN_N="75").returncode == 0
    assert "-e STATS_MIN_N=75" in lab.log.read_text()
    questions, stats = [line for line in lab.log.read_text().splitlines() if line.startswith("PODMAN run")]
    assert "--network airlock-questions-net --ip 10.89.51.11 " in questions
    assert "--network airlock-net --ip 10.89.50.10 " in stats
    assert "state/stats-access:/stats-access:ro" in stats
    assert "stats-access" not in questions and "stats-tokens" not in stats


def test_refuse_stats_without_numeric_floor(lab):
    assert lab("new", "p1", "--interactive").returncode == 0
    assert lab("stats", "up", IMAGE_VERSION="project-v1/").returncode != 0
    r = lab("claude", "p1", STATS_VERSION="project-v1/")
    assert r.returncode != 0 and "old stats container" in r.stderr
