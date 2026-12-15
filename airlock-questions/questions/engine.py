"""Runs the R engine (r/cli.R): one fresh Rscript process per request, as decided for v1.

The request goes to the process as JSON on stdin; the response is the one JSON object on stdout. The process
runs in its own process group and is killed with the whole group after the time limit. Its stderr can quote data
(R errors, warnings), so it goes only to the server's log (log=), never into a result. Only messages the engine
writes from registry ids and the question itself (error classes invalid_spec, registry, request) are kept for
the caller; other failures keep their class only.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Callable

R_DIR = Path(__file__).resolve().parents[1] / "r"
CLI = R_DIR / "cli.R"
RETURNED_MESSAGES = {"invalid_spec", "registry", "request"}


class EngineError(Exception):
    """The engine failed. category: timeout, request, registry, data, internal; message only for categories whose
    text is written by the engine from the registry or the question (never data)."""

    def __init__(self, category: str, message: str | None = None):
        super().__init__(category if message is None else f"{category}: {message}")
        self.category = category
        self.message = message


def _stderr_log(text: str) -> None:
    sys.stderr.write(text)
    sys.stderr.flush()


def call(request: dict, *, timeout: float = 120.0, rscript: str | None = None,
         log: Callable[[str], None] = _stderr_log) -> dict:
    """Run one request; return the engine's response (ok is true), or raise EngineError."""
    rscript = rscript or shutil.which("Rscript") or "Rscript"
    proc = subprocess.Popen([rscript, "--vanilla", str(CLI)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    try:
        out, err = proc.communicate(json.dumps(request).encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        out, err = proc.communicate()
        if err:
            log(err.decode(errors="replace"))
        raise EngineError("timeout") from None
    if err:
        log(err.decode(errors="replace"))
    try:
        response = json.loads(out)
    except ValueError:
        raise EngineError("internal") from None
    if proc.returncode != 0 or not isinstance(response, dict):
        raise EngineError("internal")
    if not response.get("ok"):
        category = str(response.get("error_class") or "internal")
        raise EngineError(category, response.get("message") if category in RETURNED_MESSAGES else None)
    for result in response.get("results", []):
        if not result.get("ok") and result.get("error_class") not in RETURNED_MESSAGES:
            result.pop("message", None)
    return response
