"""runner/lab.sh with a stand-in podman: `lab.sh update` (the agent image again, without the build cache, the
runner image untouched) and read-only GitHub for agents (`--secret github=FILE`): git settings passed in the
environment only, the credential helper answers for github.com with the token, SSH remotes fetch over HTTPS,
and the token never appears on a command line or in the shared HOME."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / "runner" / "lab.sh"
TOKEN = "github_pat_not_a_real_token_0123"

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None,
                                reason="needs bash and git")

PODMAN = """#!/usr/bin/env bash
echo "PODMAN $*" >> "$SMOKE_LOG"
[[ $1 == run ]] && printf '%s\\0' "$@" > "$SMOKE_ARGS"
case "$1 $2" in
  "image exists") [[ -z ${NO_RUNNER_IMAGE:-} || $3 != *-runner ]] && exit 0; exit 1 ;;
  "network exists") exit 0 ;;
  "container exists") exit 1 ;;
esac
[[ $1 == ps ]] && printf '%s\\n' ${RUNNING:-}
exit 0
"""


@pytest.fixture
def lab(tmp_path):
    for d in ("Data/meta", "Projects", "Resource", "state", "bin", "home"):
        (tmp_path / d).mkdir(parents=True)
    (tmp_path / "bin" / "podman").write_text(PODMAN)
    (tmp_path / "bin" / "podman").chmod(0o755)
    env_file = tmp_path / "site.env"
    env_file.write_text(f"DATA_DIR={tmp_path}/Data\nPROJECTS_DIR={tmp_path}/Projects\nRESOURCE_DIR={tmp_path}/Resource\n"
                        f"LAB_STATE_DIR={tmp_path}/state\nPRIVACY_PROFILE=none\n")
    env = {**os.environ, "LAB_ENV": str(env_file), "SMOKE_LOG": str(tmp_path / "podman.log"),
           "SMOKE_ARGS": str(tmp_path / "run.args"), "HOME": str(tmp_path / "home"),
           "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}"}

    def run(*args, **extra):
        return subprocess.run(["bash", str(LAB), *args], env={**env, **extra}, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL)
    run.root = tmp_path
    run.log = tmp_path / "podman.log"
    run.args = tmp_path / "run.args"
    token = tmp_path / "home" / "github_ro_token"
    token.write_text(TOKEN + "\n")
    token.chmod(0o600)
    run.token = token
    assert run("new", "p1").returncode == 0
    run.log.write_text("")
    return run


def podman_lines(lab, verb):
    return [line for line in lab.log.read_text().splitlines() if line.startswith(f"PODMAN {verb}")]


def run_env(lab) -> dict:
    """The -e options of the last podman run, as a dict."""
    args = lab.args.read_text().split("\0")
    return dict(args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-e" and "=" in args[i + 1])


# lab.sh update

def test_update_rebuilds_only_the_agent_image_without_cache(lab):
    r = lab("update", "p1")
    assert r.returncode == 0, r.stderr
    builds = podman_lines(lab, "build")
    assert len(builds) == 1
    assert "--no-cache" in builds[0] and "-t localhost/lab-p1-agent " in builds[0]
    assert "--build-arg BASE=localhost/lab-p1-runner" in builds[0] and "agent.Containerfile" in builds[0]


def test_build_still_uses_the_cache(lab):
    assert lab("build", "p1").returncode == 0
    builds = podman_lines(lab, "build")
    assert len(builds) == 2 and not any("--no-cache" in b for b in builds)
    assert "-t localhost/lab-p1-runner " in builds[0] and "-t localhost/lab-p1-agent " in builds[1]


def test_update_needs_the_runner_image_and_a_project(lab):
    r = lab("update", "p1", NO_RUNNER_IMAGE="1")
    assert r.returncode != 0 and "lab.sh build p1" in r.stderr and not podman_lines(lab, "build")
    r = lab("update", "p1", "nope")
    assert r.returncode != 0 and not podman_lines(lab, "build")  # checked before anything is built
    assert lab("update").returncode != 0


def test_update_names_agents_still_on_the_old_image(lab):
    r = lab("update", "p1", RUNNING="lab-p1-claude lab-p1-codex-2")
    assert r.returncode == 0, r.stderr
    assert "lab-p1-claude lab-p1-codex-2" in r.stderr
    assert any("name=^lab-p1-(claude|codex|agy)" in line for line in podman_lines(lab, "ps"))


# read-only GitHub

def test_no_github_settings_without_the_secret(lab):
    assert lab("claude", "p1").returncode == 0
    assert not any(k.startswith("GIT_CONFIG") for k in run_env(lab))


def test_github_secret_is_mounted_and_the_token_never_on_a_command_line(lab):
    r = lab("claude", "p1", "--secret", f"github={lab.token}")
    assert r.returncode == 0, r.stderr
    args = lab.args.read_text().split("\0")
    assert f"{lab.token}:/run/secrets/github:ro" in args
    assert TOKEN not in lab.log.read_text() and TOKEN not in lab.args.read_text()
    for f in (lab.root / "state").rglob("*"):
        assert not (f.is_file() and TOKEN in f.read_text(errors="ignore")), f
    assert "no push" in r.stderr


def git(lab, env, *args, stdin=""):
    """git with only the lab's GIT_CONFIG_* settings (and a HOME that may hold other config)."""
    e = {"HOME": str(lab.root / "home"), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1",
         "GIT_TERMINAL_PROMPT": "0", **env}
    return subprocess.run(["git", *args], env=e, input=stdin, capture_output=True, text=True, cwd=lab.root)


def github_env(lab) -> dict:
    lab("claude", "p1", "--secret", f"github={lab.token}")
    env = {k: v for k, v in run_env(lab).items() if k.startswith("GIT_CONFIG")}
    # the helper reads the token where the container has it; here, from the test's file
    return {k: v.replace("/run/secrets/github", str(lab.token)) for k, v in env.items()}


def test_git_gets_the_token_for_github_only(lab):
    env = github_env(lab)
    # another credential helper in the shared HOME is dropped for github.com
    (lab.root / "home" / ".gitconfig").write_text('[credential]\n\thelper = "!f() { echo username=u; echo password=other; }; f"\n')
    r = git(lab, env, "credential", "fill", stdin="protocol=https\nhost=github.com\npath=o/r.git\n\n")
    assert r.returncode == 0, r.stderr
    assert f"password={TOKEN}" in r.stdout.splitlines() and "username=x-access-token" in r.stdout.splitlines()
    r = git(lab, env, "credential", "fill", stdin="protocol=https\nhost=gitlab.com\n\n")
    assert TOKEN not in r.stdout  # no token for other hosts


def test_ssh_remotes_are_fetched_over_https(lab):
    env = github_env(lab)
    for remote in ("git@github.com:o/r.git", "ssh://git@github.com/o/r.git"):
        r = git(lab, env, "ls-remote", "--get-url", remote)
        assert r.stdout.strip() == "https://github.com/o/r.git", (remote, r.stdout, r.stderr)


def test_no_token_when_the_file_is_missing_or_empty(lab):
    env = github_env(lab)
    lab.token.write_text("")
    r = git(lab, env, "credential", "fill", stdin="protocol=https\nhost=github.com\n\n")
    assert "password=" not in r.stdout


def test_gh_wrapper_passes_the_token_to_gh_only(lab, tmp_path):
    fake_gh = tmp_path / "fake-gh"
    fake_gh.write_text('#!/bin/sh\necho "GH_TOKEN=${GH_TOKEN:-unset} ARGS=$*"\n')
    fake_gh.chmod(0o755)
    wrapper = tmp_path / "gh"
    wrapper.write_text((ROOT / "runner" / "agent-gh.sh").read_text()
                       .replace("/run/secrets/github", str(lab.token)).replace("/opt/gh/bin/gh", str(fake_gh)))
    wrapper.chmod(0o755)
    env = {"PATH": os.environ["PATH"]}
    r = subprocess.run([str(wrapper), "issue", "list"], env=env, capture_output=True, text=True)
    assert r.stdout.strip() == f"GH_TOKEN={TOKEN} ARGS=issue list"
    lab.token.unlink()
    r = subprocess.run([str(wrapper), "--version"], env=env, capture_output=True, text=True)
    assert r.stdout.strip() == "GH_TOKEN=unset ARGS=--version"


def test_agent_image_installs_gh_behind_the_wrapper():
    text = (ROOT / "runner" / "agent.Containerfile").read_text()
    assert "COPY agent-gh.sh /usr/local/bin/gh" in text and "/opt/gh" in text
    assert "$AGENTS gh;" in text  # the build fails if gh is missing
