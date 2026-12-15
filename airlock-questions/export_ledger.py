"""Write a project's families from the ledger into a folder (lab.sh questions ledger <project> [family...]).

    python export_ledger.py PROJECT OUT_DIR [FAMILY...]

Each family goes to OUT_DIR/<name>.json and <name>.csv, after the same final ID check as every answer of the
server (a file that would contain a string like a sample ID is not written). Runs in the airlock-questions image
with no network; uses the same settings as the server.
"""

import sys
from pathlib import Path

from airlock_core import IdGuard, settings
from airlock_core.guard import UserError
from questions.service import Config, Service


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 2
    project, out, families = argv[1], Path(argv[2]), argv[3:]
    try:
        settings.analysis_rules()
        guard = IdGuard(settings.sample_id_file(), min_len=settings.min_id_len())
        guard.ensure()
        service = Service(Config.from_env(), guard)
        for line in service.export_ledger(project, out, families or None):
            print(line)
    except (UserError, settings.SettingError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
