"""Launch the real shell wrapper in a terminal, with local stand-ins for Podman and the release URLs."""

import os
import pty
import select
import subprocess
from pathlib import Path

import pytest

from runner import check_update

LAB = Path(__file__).resolve().parents[1] / "runner/lab.sh"

PODMAN = r'''#!/bin/bash
echo "podman $*" >> "$LOG"
case "$1 $2" in
  "container exists") exit 1 ;;
  "image inspect") printf '%064d arm64\n' "${IMAGE_ID:-1}" ;;
  "build "*) exit "${BUILD_STATUS:-0}" ;;
  "run "*)
    case "$*" in
      *"--entrypoint timeout"*)
        case "$*" in
          *"claude --version") echo "1.9.1 (Claude Code)" ;;
          *"codex --version") echo "codex-cli 1.9.1" ;;
          *"agy --version") echo "agy version 1.9.1" ;;
        esac ;;
    esac ;;
esac
exit 0
'''

CURL = r'''#!/bin/bash
echo "curl $*" >> "$LOG"
case "$*" in
  *downloads.claude.ai/*) echo "$LATEST" ;;
  *api.github.com/repos/openai/codex/*) echo "{\"tag_name\":\"rust-v$LATEST\"}" ;;
  *antigravity-cli-*/manifests/linux_arm64.json) echo "{\"version\":\"$LATEST\"}" ;;
  *) exit 2 ;;
esac
exit "${CURL_STATUS:-0}"
'''


@pytest.fixture
def launch(tmp_path):
    for d in ["Projects/p", "Data", "Resource", "state", "bin"]:
        (tmp_path / d).mkdir(parents=True)
    for tool, script in [("podman", PODMAN), ("curl", CURL)]:
        f = tmp_path / "bin" / tool
        f.write_text(script)
        f.chmod(0o755)
    log = tmp_path / "log"
    settings = tmp_path / "site.env"
    settings.write_text(f"PROJECTS_DIR={tmp_path}/Projects\nDATA_DIR={tmp_path}/Data\n"
                        f"RESOURCE_DIR={tmp_path}/Resource\nLAB_STATE_DIR={tmp_path}/state\nPRIVACY_PROFILE=none\n")

    def run(tool, *args, answer="", **extra):
        log.write_text("")
        env = dict(os.environ, PATH=f"{tmp_path}/bin:{os.environ['PATH']}", LAB_ENV=str(settings),
                   LOG=str(log), LATEST="1.10.0", LAB_CHECK_UPDATES="1")
        env.update(extra)
        master, slave = pty.openpty()
        try:
            os.write(master, (answer + "\n").encode())
            p = subprocess.run(["bash", str(LAB), tool, "p", *args], env=env,
                               stdin=slave, stdout=slave, stderr=slave, timeout=12)
            screen = b""
            while select.select([master], [], [], 0.05)[0]:
                screen += os.read(master, 4096)
        finally:
            os.close(master)
            os.close(slave)
        assert p.returncode == 0, screen.decode()
        calls = log.read_text()
        assert f"localhost/lab-p-agent {tool}" in calls
        return screen.decode(), calls
    return run


@pytest.mark.parametrize("tool", ["claude", "codex", "agy"])
def test_check_then_confirm(launch, tool):
    prompt, log = launch(tool, "--ro", "--resume")
    assert "1.9.1 → 1.10.0" in prompt and "[y/N]" in prompt
    assert "podman build" not in log and f"{tool} --resume" in log
    probe = next(line for line in log.splitlines() if "--entrypoint timeout" in line)
    assert "--network none" in probe and " -v " not in probe and " -e " not in probe
    prompt, log = launch(tool, answer="N")
    assert "[y/N]" in prompt and "podman build" not in log
    assert "curl " not in log and "--entrypoint timeout" not in log
    _, log = launch(tool, answer="y")
    assert log.count("podman build") == 1
    assert "--no-cache -t localhost/lab-p-agent " in log
    assert "-t localhost/lab-p-runner" not in log
    assert log.index("podman build") < log.index("podman run --rm -it")


def test_latest_cache_expires_and_local_version_tracks_image(launch, tmp_path):
    _, log = launch("agy")
    assert "linux_arm64.json" in log
    _, log = launch("agy", IMAGE_ID="2")
    assert "curl " not in log and "--entrypoint timeout" in log
    cache = tmp_path / "state/update-checks/agy-arm64-latest"
    os.utime(cache, (1, 1))
    screen, log = launch("agy", IMAGE_ID="2", LATEST="1.9.1")
    assert "curl " in log and "[y/N]" not in screen
    cache.write_text("broken")
    screen, log = launch("agy", LATEST="1.8.0")
    assert "curl " in log and "[y/N]" not in screen


def test_check_failure_does_not_prevent_launch_or_cache_an_error(launch):
    for env in [dict(CURL_STATUS="28"), dict(LATEST="unknown")]:
        screen, log = launch("claude", answer="y", **env)
        assert "curl " in log and "[y/N]" not in screen and "podman build" not in log
    screen, log = launch("claude", answer="y", BUILD_STATUS="125")
    assert "update failed" in screen and "podman build" in log


def test_no_check_when_disabled_or_printing_version(launch):
    for screen, log in [launch("agy", LAB_CHECK_UPDATES="0"), launch("claude", "--version"),
                        launch("codex", "exec", "run"), launch("claude", "--model", "sonnet", "-p", "run")]:
        assert "curl " not in log and "--entrypoint timeout" not in log and "[y/N]" not in screen


def test_only_version_is_compared(monkeypatch):
    for display in ["2.1.0 (Claude Code)", "codex-cli 2.1.0", "Antigravity CLI v2.1.0"]:
        monkeypatch.setattr(check_update, "output", lambda *_: display)
        assert check_update.installed("agy", "id") == "2.1.0"
