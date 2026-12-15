"""Install demo tasks and instructions. lab.sh owns the access policy and MCP configuration."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PROJECT = "airlock-demo"
sys.path.insert(0, str(REPO / "runner"))
from configure_agent import write

AUTONOMOUS_PERMISSIONS = {"permissions": {"allow": [
    "mcp__questions", "Edit(NOTES.md)", "Write(NOTES.md)", "Edit(results/**)", "Write(results/**)"]}}


def main(mode: str, demo: Path) -> None:
    p = demo / "Projects" / PROJECT
    src = REPO / "demo" / "project"
    settings = p / ".claude" / "settings.json"
    if settings.parent.is_symlink():
        sys.exit("demo: .claude must not be a symlink")
    if mode == "autonomous":
        write(p / "TASK.md", (src / "TASK.md").read_text())
        write(p / "AGENTS.md", (src / "AGENTS-autonomous.md").read_text())
        settings.parent.mkdir(exist_ok=True)
        write(settings, json.dumps(AUTONOMOUS_PERMISSIONS, indent=2) + "\n")
    else:
        write(p / "TASK.md", (src / "TASK-interactive.md").read_text())
        text = (REPO / "runner" / "project-AGENTS.md").read_text()
        for k, v in {"PROJECT_NAME": PROJECT, "HOST_DATA_DIR": str(demo / "Data"),
                     "HOST_PROJECTS_DIR": str(demo / "Projects")}.items():
            text = text.replace(k, v)
        write(p / "AGENTS.md", text)
        settings.unlink(missing_ok=True)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("autonomous", "interactive"):
        sys.exit(__doc__)
    main(sys.argv[1], Path(sys.argv[2]))
