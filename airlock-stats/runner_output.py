"""Show a runner log in the terminal only if it is safe to paste to Claude.

lab.sh saves the runner's full output to Data/projects/<project>/logs/ and then calls this
(inside the airlock-stats image, without network) to decide what the terminal shows:

- no sample-ID-like strings (strict check, short IDs included): the last lines of the log
- otherwise: only the exit status, the error types found, and where the full log is

guard.mask() is not used on purpose: it only catches IDs of MIN_ID_LEN_FOR_SUBSTRING or more
characters, so short numeric IDs (e.g. KeyError: '17') would slip through.

Usage: python runner_output.py LOG_FILE EXIT_STATUS SHOWN_LOG_PATH [MAX_LINES]
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from airlock_core import settings
from airlock_core.guard import IdGuard, UserError

ERROR_TYPES = re.compile(r"\b([A-Z][A-Za-z]*(?:Error|Exception))\b")


def main(argv: list[str]) -> int:
    log, status, shown_path = Path(argv[1]), argv[2], argv[3]
    max_lines = int(argv[4]) if len(argv) > 4 else 200
    text = log.read_text(errors="replace")
    print(f"--- runner exited with status {status}; full log: {shown_path}")
    if not text.strip():
        print("(no output)")
        return 0
    guard = IdGuard(settings.sample_id_file())
    try:
        guard.ensure()
        has_id = guard.text_has_id(text, strict=True)
    except UserError as e:
        print(f"Output withheld: {e}")
        return 0
    if not has_id:
        lines = text.splitlines()
        if len(lines) > max_lines:
            print(f"(last {max_lines} of {len(lines)} lines)")
        print("\n".join(lines[-max_lines:]))
        return 0
    types = sorted({t for t in ERROR_TYPES.findall(text) if not guard.text_has_id(t, strict=True)})
    r_error = any(l.startswith("Error") for l in text.splitlines())
    found = ", ".join(types + (["R error"] if r_error else [])) or "none recognized"
    print("Output withheld: it contains strings that look like sample IDs, so it is not safe to paste to Claude.")
    print(f"Error types found: {found}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
