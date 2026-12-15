"""Audit log: one JSON line per tool call, with the full result, kept on the real-data side.

The log holds what was returned and what was withheld (status "blocked"), so it contains real results
and must never be readable by an agent. Writing it never fails a call.
"""

from __future__ import annotations

import json
import time
from pathlib import Path


class AuditLog:
    def __init__(self, log_dir: Path | str, name: str = "calls.jsonl"):
        self.path = Path(log_dir) / name

    def write(self, tool: str, args: dict, result: str, status: str, extra: dict | None = None) -> None:
        """extra: more fields for this record (e.g. caller, spec_id, canonical spec, released or withheld, row
        hashes); they never replace the standard fields."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            rec = {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": tool, "args": args,
                   "status": status, "chars": len(result), "result": result}
            for k, v in (extra or {}).items():
                rec.setdefault(k, v)
            with open(self.path, "a") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass
