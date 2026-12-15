"""Check the requested agent's image against its installer source. Never install from this helper."""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TTL = 24 * 60 * 60
# Match runner/agent.Containerfile and the manifest used by antigravity.google/cli/install.sh.
URLS = {
    "claude": "https://downloads.claude.ai/claude-code-releases/latest",
    "codex": "https://api.github.com/repos/openai/codex/releases/latest",
    "agy": "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_{arch}.json",
}
VERSION = re.compile(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}")


def output(args, timeout):
    return subprocess.check_output(args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   timeout=timeout, text=True).strip()


def latest(tool, arch):
    url = URLS[tool].format(arch=arch)
    body = output(["curl", "-qfsSL", "--proto", "=https", "--max-time", "3",
                   "--max-filesize", "2097152", url], 4)
    if tool == "codex":
        return json.loads(body)["tag_name"].removeprefix("rust-v")
    if tool == "agy":
        return json.loads(body)["version"].removeprefix("v")
    return body


def installed(tool, image_id):
    # Probe the immutable image with no project, data, agent HOME, secrets or network.
    text = output(["podman", "run", "--rm", "--pull=never", "--network", "none",
                   "--cap-drop", "all", "--security-opt", "no-new-privileges",
                   "--entrypoint", "timeout", image_id, "4", tool, "--version"], 7)
    for line in text.splitlines():
        match = re.match(r"(?i)^\s*(?:(?:claude code|codex(?:-cli)?|agy|antigravity(?: cli)?)\s+)?"
                         r"(?:version[: ]+)?v?(" + VERSION.pattern + r")(?=\s|$)", line)
        if match:
            return match[1]
    raise ValueError("unrecognized CLI version")


def cached(path, fetch):
    try:
        if 0 <= time.time() - path.stat().st_mtime < TTL:
            value = path.read_text().strip()
            if VERSION.fullmatch(value):
                return value
    except (OSError, UnicodeError):
        pass
    value = fetch()
    if not VERSION.fullmatch(value):
        raise ValueError("unrecognized release version")
    # Two sessions may check at once. Never let the other one read a partial version.
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as tmp:
        tmp.write(value + "\n")
    os.replace(tmp.name, path)
    return value


def check(tool, image, state):
    info = output(["podman", "image", "inspect", "--format", "{{.Id}} {{.Architecture}}", image], 3)
    image_id, arch = info.split()
    if not re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", image_id) or arch not in ("amd64", "arm64"):
        raise ValueError("invalid image metadata")
    cache = Path(state) / "update-checks"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    current = cached(cache / f"{tool}-{image_id}", lambda: installed(tool, image_id))
    key = f"agy-{arch}" if tool == "agy" else tool
    available = cached(cache / f"{key}-latest", lambda: latest(tool, arch))
    if tuple(map(int, current.split("."))) < tuple(map(int, available.split("."))):
        return f"{current} → {available}"
    return ""


if __name__ == "__main__":
    try:
        print(check(*sys.argv[1:]))
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        # An unavailable registry, unsupported output or unwritable cache must never prevent launch.
        sys.exit(1)
