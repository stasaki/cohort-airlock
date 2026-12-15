"""cohort-airlock airlock_core: disclosure control shared by every airlock server and tool.

Standard library only, so host scripts and runner containers can import it without extra packages.

Public API:
    IdGuard          load the sample ID list; find and mask IDs in text and file names
    PrivacyRules     column rules (ages, dates, geography, per-person tables) for files that leave the real side
    UserError        an error whose message is safe to show to an agent
    safe_path        resolve a path, refusing anything outside a base folder
    norm             the normalization IDs and column names are compared with
    sig, small       number format (4 significant digits) and minimum-cell suppression
    AuditLog         one JSON line per call, with the full result, on the real side
    run_checked      wrap a tool: safe errors, the final ID check, truncation, the audit log
    PseudoIdMap, assign, read_id_list   pseudo-IDs for sample-level results
    settings         environment settings (sample ID list, privacy rule files, MIN_CELL, analysis rules, ...)
    format_number, sanitize_text        numbers and messages as an analysis airlock releases them
    check_rows, withheld_rows, Verdict  the release check of analysis rows and what a withheld result keeps
    ProjectTokens    the calling project, from a bearer token (airlock_core.caller)
"""

from airlock_core import settings
from airlock_core.audit import AuditLog
from airlock_core.caller import ProjectTokens
from airlock_core.cells import format_number, sanitize_text, sig, small
from airlock_core.guard import IdGuard, PrivacyRules, UserError, norm, safe_path
from airlock_core.pseudo_ids import PseudoIdMap, assign, read_id_list
from airlock_core.release import WITHHELD, Verdict, check_rows, run_checked, withheld_rows

__all__ = ["AuditLog", "IdGuard", "PrivacyRules", "ProjectTokens", "PseudoIdMap", "UserError", "Verdict",
           "WITHHELD", "assign", "check_rows", "format_number", "norm", "read_id_list", "run_checked", "safe_path",
           "sanitize_text", "settings", "sig", "small", "withheld_rows"]
