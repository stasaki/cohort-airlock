"""airlock-questions MCP server: pre-specified association analyses on one cohort, aggregate rows only.

Tools: describe_registry, describe_variable, describe_panel, describe_question, run_question, run_scan,
declare_family, run_family, get_ledger. The work and the release
path are in questions/service.py; this file adds the caller's project (from its bearer token) and returns every
answer through airlock_core.release.run_checked (safe errors, the final ID check, the audit log).

Settings: see questions/service.py and docs/airlock-questions-plan.md. Also QUESTIONS_TOKENS_FILE (default
<state>/tokens; airlock_core.caller), LOG_DIR (default <state>/logs), ALLOWED_HOSTS, HOST, PORT.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from airlock_core import AuditLog, IdGuard, ProjectTokens, run_checked, settings
from airlock_core.guard import UserError
from questions.service import Config, Service

try:
    RULES = settings.analysis_rules()  # also requires PRIVACY_PROFILE
    CONFIG = Config.from_env()
except settings.SettingError as e:
    raise SystemExit(f"Refusing to start: {e}") from None
GUARD = IdGuard(settings.sample_id_file(), min_len=settings.min_id_len())
SERVICE = Service(CONFIG, GUARD)
TOKENS = ProjectTokens(os.environ.get("QUESTIONS_TOKENS_FILE", str(CONFIG.state_dir / "tokens")))
LOG_DIR = Path(os.environ.get("LOG_DIR", str(CONFIG.state_dir / "logs")))
MAX_RETURN_CHARS = int(os.environ.get("MAX_RETURN_CHARS", "200000"))
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    "ALLOWED_HOSTS", "airlock-questions:8000,localhost:8000,127.0.0.1:8000").split(",") if h.strip()]

mcp = MCPServer(
    "questions",
    instructions=(
        "This server answers pre-specified association questions on one cohort and returns aggregate rows only. "
        "Call describe_registry to see the variables, outcomes, populations, modifiers and panels (e.g. omics) "
        "that can be asked about. describe_variable and describe_panel show what a variable or panel looks like "
        "(counts, distributions; no rows). describe_question shows a question's model, covariates and sample size without "
        "fitting it. run_question fits it; every question belongs to a family (multiple-testing correction is "
        "over the family: fdr, n_tests). A panel feature is \"<panel>:<feature>\" as x or y; run_scan fits every "
        "feature of a panel (\"<panel>:*\") and counts each as a test. declare_family fixes a family's questions "
        "in advance and run_family fits them all; get_ledger lists a family's results. A withheld result shows "
        "only the reason category."
    ),
)


def _project(ctx) -> str:
    headers = getattr(ctx, "headers", None) or {}
    project = TOKENS.project(headers.get("authorization"))
    if project is None:
        raise UserError("This tool needs your project's token (the Authorization header from the project's MCP "
                        "configuration). Ask the lab to run: lab.sh questions enable <project>.")
    return project


def _run(tool: str, args: dict, fn, extra: dict) -> str:
    return run_checked(tool, args, fn, guard=GUARD, audit=AuditLog(LOG_DIR), max_chars=MAX_RETURN_CHARS,
                       extra=extra)


@mcp.tool()
def describe_registry(ctx: Context) -> str:
    """The cohort's registry: variables (with roles exposure / outcome / covariate), outcomes with their model and
    covariate sets, named populations and modifiers. No data is read."""
    headers = getattr(ctx, "headers", None) or {}
    extra = {"caller": TOKENS.project(headers.get("authorization"))}  # logged when known; no token needed
    return _run("describe_registry", {}, SERVICE.describe_registry, extra)


@mcp.tool()
def describe_variable(variable: str, ctx: Context, population: str = "all") -> str:
    """What one variable looks like in a named population, without fitting anything: n and missing; for a
    continuous variable mean, SD and the 5/25/50/75/95th percentiles; for a categorical one the count per level;
    for a slope outcome people, visits and follow-up; for a time-to-event outcome people at risk, events and
    follow-up. variable: a registry variable id or a panel feature ("<panel>:<feature>"). Small counts are shown
    as "<min_cell"."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.describe_variable(extra["caller"], variable, population)
    return _run("describe_variable", {"variable": variable, "population": population}, fn, extra)


@mcp.tool()
def describe_panel(panel: str, ctx: Context, population: str = "all") -> str:
    """A panel (e.g. an omics panel) in a named population: number of features, people measured, people per
    feature, the missing fraction and the distribution of all values."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.describe_panel(extra["caller"], panel, population)
    return _run("describe_panel", {"panel": panel, "population": population}, fn, extra)


@mcp.tool()
def describe_question(spec: dict[str, str], ctx: Context) -> str:
    """A question without fitting it: its canonical form and spec_id, formula, covariates, population, and the
    sample size after complete cases (n, n_obs, n_events), whether it is cached, and its family so far.
    spec: {"x": exposure, "y": outcome, "s": "none" or a modifier, "population": ..., "covariates": ...,
    "method": "default", "family": optional}."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.describe_question(extra["caller"], spec, extra)
    return _run("describe_question", {"spec": spec}, fn, extra)


@mcp.tool()
def run_question(spec: dict[str, str], ctx: Context) -> str:
    """Fit a question and return its rows (one for s = none; reference stratum, other stratum and interaction for
    a modifier), with the family's current n_tests and fdr. spec must include "family": a name for the set of
    questions this one is corrected with (yours are <project>/<name>). The same question counts once per family."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.run_question(extra["caller"], spec, extra)
    return _run("run_question", {"spec": spec}, fn, extra)


@mcp.tool()
def run_scan(spec: dict[str, str], ctx: Context, top: int = 20) -> str:
    """Fit a question for every feature of a panel: x or y is "<panel>:*". Each feature is one test of the family
    (n_tests grows by the number of features). Returns the features by status, how many have fdr < 0.05 in each
    direction, and the top rows by p (top: 0 to 50). All rows: get_ledger with the family."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.run_scan(extra["caller"], spec, top, extra)
    return _run("run_scan", {"spec": spec, "top": top}, fn, extra)


@mcp.tool()
def declare_family(family: str, purpose: str, specs: list[dict[str, str]], ctx: Context) -> str:
    """Declare a family in advance (like a preregistration): its purpose and the full list of questions. Only
    those questions can then be asked in it, and its fdr counts every declared question from the start.
    Nothing is fitted."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.declare_family(extra["caller"], family, purpose, specs)
    return _run("declare_family", {"family": family, "purpose": purpose, "specs": specs}, fn, extra)


@mcp.tool()
def run_family(family: str, ctx: Context) -> str:
    """Fit every declared question of a declared family that has not run yet, in one call, and return each one's
    rows in short form (a scan: its summary), with the family's n_tests and fdr."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.run_family(extra["caller"], family, extra)
    return _run("run_family", {"family": family}, fn, extra)


@mcp.tool()
def get_ledger(ctx: Context, family: str = "", format: str = "table", fdr_below: float = 0, top: int = 0,
               columns: str = "all") -> str:
    """Your project's families (no family given), or one family's questions and released rows with the current
    n_tests and fdr. format: "table" (JSON) or "csv". Filters: fdr_below (only rows with fdr below it), top (only
    the top rows by p), columns ("all" or "compact"). To save a family into the project: lab.sh questions ledger."""
    extra: dict = {}

    def fn():
        extra["caller"] = _project(ctx)
        return SERVICE.get_ledger(extra["caller"], family or None, format, fdr_below=fdr_below or None,
                                  top=top or None, columns=columns)
    return _run("get_ledger", {"family": family, "format": format, "fdr_below": fdr_below, "top": top,
                               "columns": columns}, fn, extra)


def _refuse_if_writable(root: Path) -> None:
    """The data must be mounted read-only."""
    try:
        with tempfile.NamedTemporaryFile(dir=root):
            pass
    except OSError:
        return
    raise SystemExit(f"Refusing to start: {root} is writable. Mount the data read-only.")


if __name__ == "__main__":
    _refuse_if_writable(CONFIG.data_root)
    print(f"airlock-questions: registry {CONFIG.registry} ({SERVICE.registry.version}); sources "
          + ", ".join(f"{k}={v}" for k, v in SERVICE.files.items())
          + f"; privacy rules {', '.join(str(p) for p in settings.privacy_rules_files())}"
          + f"; rules {', '.join(f'{k}={v}' for k, v in RULES.items() if k != 'rules_hash')}; "
          + f"engine {SERVICE.engine_hash()[:12]}; state {CONFIG.state_dir}", file=sys.stderr, flush=True)
    mcp.run(
        transport="streamable-http",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=ALLOWED_HOSTS, allowed_origins=[]),
    )
