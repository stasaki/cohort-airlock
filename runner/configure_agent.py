"""Keep lab-managed MCP entries and unmodified instruction templates in sync with host policy."""

import json
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def check(path):
    if path.is_symlink() or (path.exists() and not path.is_file()):
        sys.exit(f"lab: expected a regular file: {path}")


def read(path, default=""):
    check(path)
    return path.read_text() if path.exists() else default


def write(path, value):
    if read(path, None) == value:
        return
    # These files are controlled by agents. Never follow a link or truncate a linked inode.
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        tmp.write(value)
    os.replace(tmp.name, path)


def instructions(project, data, interactive):
    def template(name):
        return ((HERE / name).read_text().replace("PROJECT_NAME", project.name)
                .replace("HOST_DATA_DIR", data).replace("HOST_PROJECTS_DIR", str(project.parent)))

    rules = project / "AGENTS.md"
    auto, custom = template("autonomous-AGENTS.md"), template("project-AGENTS.md")
    if read(rules, None) in (None, auto, custom):
        write(rules, custom if interactive else auto)
    claude = project / "CLAUDE.md"
    if not claude.exists():
        write(claude, "@AGENTS.md\n")


def codex(home, servers):
    f = home / ".codex/config.toml"
    lines = read(f).splitlines()
    # Manage only these two server sections, keeping the user's other settings.
    out, skip = [], False
    for line in lines:
        if re.match(r"^\s*\[", line):
            skip = bool(re.match(r"^\s*\[\s*mcp_servers\.(stats|questions)\s*\]", line))
        if not skip:
            out.append(line)
    lines = out
    for name, server in servers.items():
        lines.extend([f"[mcp_servers.{name}]", f'url = {json.dumps(server["url"])}',
                      f'bearer_token_env_var = "AIRLOCK_{name.upper()}_TOKEN"'])
    if not servers:
        write(f, "\n".join(lines) + "\n")
        return

    def span(table):
        header = re.compile(r"^\s*\[\s*" + re.escape(table) + r"\s*\]\s*(#.*)?$")
        for i, line in enumerate(lines):
            if header.match(line):
                j = i + 1
                while j < len(lines) and not re.match(r"^\s*\[", lines[j]):
                    j += 1
                return i, j
        return None

    def ensure(table, key, make):
        found = span(table)
        if found is None:
            lines.extend(["", f"[{table}]", make(None)])
            return
        i, j = found
        for k in range(i + 1, j):
            m = re.match(r"^\s*" + key + r"\s*=\s*(.*?)\s*$", lines[k])
            if m:
                lines[k] = make(m.group(1))
                return
        lines.insert(i + 1, make(None))

    def exclude(old):
        value = (old or "[]").split("#")[0].strip()
        if not (value.startswith("[") and value.endswith("]")):
            sys.exit(f"lab: expected an inline shell_environment_policy.exclude list in {f}")
        inner = value[1:-1].strip().rstrip(",")
        for name in servers:
            key = f"AIRLOCK_{name.upper()}_TOKEN"
            if key not in inner:
                inner += (", " if inner else "") + f'"{key}"'
        return f"exclude = [{inner}]"

    ensure("features", "shell_snapshot", lambda old: "shell_snapshot = false  # lab.sh: no environment snapshots")
    ensure("shell_environment_policy", "exclude", exclude)
    write(f, "\n".join(lines) + "\n")
    for g in sorted((home / ".codex").rglob("*")):
        if g.is_symlink() or not g.is_file() or g == f:
            continue
        try:
            content = g.read_bytes()
            holds = b"AIRLOCK_QUESTIONS_TOKEN=" in content or b"AIRLOCK_STATS_TOKEN=" in content
        except OSError:
            continue
        if holds and "snapshot" in str(g.relative_to(home)).lower():
            g.unlink()
            print(f"lab: removed {g} (a Codex shell snapshot with an airlock token)", file=sys.stderr)
        elif holds:
            print(f"lab: warning: {g} contains an airlock token; check and remove it", file=sys.stderr)


def configure(project, home, interactive, stats_url, questions_url, questions, data, state):
    os.umask(0o077)
    for d in (home, home / ".codex", home / ".claude", home / ".gemini", home / ".gemini/config"):
        if d.is_symlink():
            sys.exit(f"lab: refusing agent HOME symlink: {d}")
        d.mkdir(parents=True, exist_ok=True)
    servers = {}
    for name, url, enabled in [("questions", questions_url, questions), ("stats", stats_url, interactive)]:
        if enabled:
            servers[name] = {"type": "http", "url": url, "headers": {
                "Authorization": "Bearer ${AIRLOCK_" + name.upper() + "_TOKEN}"}}

    mcp = project / ".mcp.json"
    cfg = json.loads(read(mcp, "{}"))
    entries = cfg.setdefault("mcpServers", {})
    for key in ("stats", "questions"):
        entries.pop(key, None)
    entries.update(servers)
    write(mcp, json.dumps(cfg, indent=2) + "\n")
    settings = home / ".claude/settings.json"
    cfg = json.loads(read(settings, "{}"))
    keep = [k for k in cfg.get("enabledMcpjsonServers", []) if k not in ("stats", "questions")]
    cfg["enabledMcpjsonServers"] = keep + list(servers)
    write(settings, json.dumps(cfg, indent=2) + "\n")
    codex(home, servers)

    # agy does not expand header variables. Its stats credential lives only in this
    # project's private interactive HOME and is revoked on downgrade.
    gemini = home / ".gemini/config/mcp_config.json"
    cfg = json.loads(read(gemini, "{}"))
    entries = cfg.setdefault("mcpServers", {})
    entries.pop("questions", None)
    entries.pop("stats", None)
    if interactive:
        token = (state / "stats-tokens" / project.name).read_text().strip()
        entries["stats"] = {"serverUrl": stats_url, "headers": {"Authorization": "Bearer " + token}}
    write(gemini, json.dumps(cfg, indent=2) + "\n")
    instructions(project, data, interactive)


if __name__ == "__main__":
    p, h, mode, stats, questions, enabled, data, state = sys.argv[1:]
    configure(Path(p), Path(h), mode == "interactive", stats, questions, enabled == "1", data, Path(state))
