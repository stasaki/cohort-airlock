"""Host-only project policy. lab.sh keeps fd 9 open across the check and container lifetime."""

import fcntl
import json
import os
import pwd
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from airlock_core.caller import ProjectTokens, add_project, remove_project
from runner.configure_agent import configure


def policy(root, project, action, requested, projects, data, stats_url, questions_url):
    def update_settings(mode):
        configure(Path(projects) / project, root / "agent-homes" / project / mode, mode == "interactive",
                  stats_url, questions_url, (root / "questions-tokens" / project).is_file(), data, root)

    token = root / "stats-tokens" / project
    hashes = root / "stats-access" / "tokens"

    def valid_grant():
        return token.is_file() and ProjectTokens(hashes).project("Bearer " + token.read_text().strip()) == project

    # flock belongs to the open file description inherited from bash. Never upgrade a
    # live session in place, even while podman is still creating its container.
    write = action in ("new", "set")
    try:
        fcntl.flock(9, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit(f"lab: {project} is busy. Stop its sessions before changing mode.")
    history = root / "modes" / (project + ".jsonl")
    old = None
    if history.exists():
        journal = history.read_text()
        if not journal.endswith("\n"):
            raise ValueError("truncated mode history")
        for line in journal.splitlines():
            entry = json.loads(line)
            if (entry["project"] != project or entry["from"] != old
                    or entry["to"] not in ("interactive", "autonomous")):
                raise ValueError("invalid mode history")
            old = entry["to"]
        if old is None:
            raise ValueError("empty mode history")
    if action == "history":
        return journal.rstrip() if old else "No recorded changes (default autonomous)"
    if not write:
        if old == "interactive" and not valid_grant():
            sys.exit(f"lab: incomplete grant. Reapply lab.sh mode {project} --interactive or --autonomous")
        return old or "autonomous"
    if requested not in ("interactive", "autonomous"):
        raise ValueError("invalid mode")
    if action == "new" and old and old != requested:
        sys.exit(f"lab: project already configured. Use lab.sh mode {project} --{requested}")
    if old == requested and (old == "autonomous" or valid_grant()):
        update_settings(old)
        return old

    # Also catch detached RStudio and sessions started with an older lab.sh.
    running = subprocess.check_output([
        "podman", "ps", "-a", "--filter", f"name=^lab-{project}-(claude|codex|agy|rstudio|runner)(-[0-9]+)?$",
        "--format", "{{.Names}}"], text=True).strip()
    if running:
        sys.exit(f"lab: stop the project's containers before changing mode: {running}")

    def record_change():
        record = {"time": datetime.now(timezone.utc).isoformat(), "project": project,
                  "uid": os.getuid(), "user": pwd.getpwuid(os.getuid()).pw_name,
                  "from": old, "to": requested}
        with history.open("a") as out:
            print(json.dumps(record), file=out)
            out.flush()
            os.fsync(out.fileno())

    # Serialize changes to the shared hash file. Revoke before touching any
    # agent-controlled file on downgrade. On upgrade publish the grant last.
    with (root / "modes" / ".stats.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if requested == "autonomous":
            remove_project(hashes, project)
            token.unlink(missing_ok=True)
            record_change()
            update_settings(requested)
        else:
            token.parent.mkdir(exist_ok=True, mode=0o700)
            hashes.parent.mkdir(exist_ok=True, mode=0o700)
            with tempfile.TemporaryDirectory(dir=root / "modes") as stage:
                pending = Path(stage) / "tokens"
                if hashes.exists():
                    pending.write_bytes(hashes.read_bytes())
                token.write_text(add_project(pending, project) + "\n")
                try:
                    update_settings(requested)
                    record_change()
                    os.replace(pending, hashes)
                except BaseException:
                    token.unlink(missing_ok=True)
                    raise
    return requested


if __name__ == "__main__":
    os.umask(0o077)
    try:
        print(policy(Path(sys.argv[1]), *sys.argv[2:]))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as e:
        sys.exit(f"lab: cannot verify or update project mode: {e}")
