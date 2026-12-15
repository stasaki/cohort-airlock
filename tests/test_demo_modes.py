"""demo/apply_mode.py: the autonomous mode gives the demo agent airlock-questions only (task, rules, MCP
configurations); the interactive mode puts airlock-stats and the runner task back."""

import json
import subprocess
import sys
from pathlib import Path

from test_lab_questions import lab

ROOT = Path(__file__).resolve().parents[1]


def apply(mode: str, tmp: Path) -> None:
    subprocess.run([sys.executable, str(ROOT / "demo" / "apply_mode.py"), mode, str(tmp)], check=True)


def test_autonomous_then_interactive(tmp_path, lab):
    assert lab("new", "airlock-demo").returncode == 0
    assert lab("questions", "enable", "airlock-demo").returncode == 0
    p = tmp_path / "Projects" / "airlock-demo"
    homes = tmp_path / "state" / "agent-homes" / "airlock-demo"
    apply("autonomous", tmp_path)
    assert list(json.loads((p / ".mcp.json").read_text())["mcpServers"]) == ["questions"]
    assert "run_scan" in (p / "TASK.md").read_text() and "lab run" not in (p / "TASK.md").read_text()
    assert "only through the `questions` MCP server" in (p / "AGENTS.md").read_text()
    allow = json.loads((p / ".claude" / "settings.json").read_text())["permissions"]["allow"]
    assert "mcp__questions" in allow and not any("Bash" in a for a in allow)
    codex = (homes / "autonomous" / ".codex" / "config.toml").read_text()
    assert "mcp_servers.stats" not in codex and "[mcp_servers.questions]" in codex and "bearer_token_env_var" in codex
    gemini = json.loads((homes / "autonomous" / ".gemini" / "config" / "mcp_config.json").read_text())
    assert "stats" not in gemini["mcpServers"]
    apply("autonomous", tmp_path)  # idempotent
    assert list(json.loads((p / ".mcp.json").read_text())["mcpServers"]) == ["questions"]

    assert lab("mode", "airlock-demo", "--interactive").returncode == 0
    apply("interactive", tmp_path)
    assert set(json.loads((p / ".mcp.json").read_text())["mcpServers"]) == {"stats", "questions"}
    assert "lab.sh run airlock-demo" in (p / "AGENTS.md").read_text() and not (p / ".claude" / "settings.json").exists()
    assert "src/" in (p / "TASK.md").read_text()
    codex = (homes / "interactive" / ".codex" / "config.toml").read_text()
    assert codex.count("[mcp_servers.stats]") == 1 and "[mcp_servers.questions]" in codex


def test_demo_uses_lab_policy_even_with_stale_mode_file(tmp_path, lab):
    import os
    assert lab("new", "airlock-demo").returncode == 0
    assert lab("questions", "enable", "airlock-demo").returncode == 0
    for marker in (".cohort-airlock-demo", ".ready"):
        (tmp_path / marker).touch()
    (tmp_path / "mode").write_text("interactive\n")
    with (tmp_path / "site.env").open("a") as f:
        f.write("QUESTIONS_NET=demo-airlock-questions-net\n")
    wrapper = tmp_path / "lab"
    wrapper.write_text(f'#!/bin/bash\nexec bash "{ROOT}/runner/lab.sh" "$@"\n')
    wrapper.chmod(0o755)
    podman = tmp_path / "bin/podman"
    podman.write_text(podman.read_text().replace("case ", '[[ $1 == container && $3 == demo-* ]] && exit 0\ncase '))
    env = dict(os.environ, LAB_ENV=str(tmp_path / "site.env"), SMOKE_LOG=str(lab.log),
               PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}")
    for flags, mode in [([], "autonomous"), (["--interactive"], "interactive"),
                        ([], "interactive"), (["--autonomous"], "autonomous")]:
        subprocess.run(["bash", str(ROOT / "demo/up.sh"), "--dir", str(tmp_path), *flags], env=env, check=True)
        assert lab("mode", "airlock-demo").stdout.strip() == mode
