"""Settings shared by every component, read from environment variables.

One place for the defaults, so the server, the export, the runner log check, the inventory and
pseudo_ids agree on where the sample ID list and the privacy rules are. See docs/configuration.md.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

CORE_DIR = Path(__file__).resolve().parent


def data_root() -> Path:
    """DATA_ROOT: the real data, read-only (default /data)."""
    return Path(os.environ.get("DATA_ROOT", "/data"))


def sample_id_file() -> Path:
    """SAMPLE_ID_FILE: the sample ID list, one ID per line (default DATA_ROOT/meta/sample_ids.txt)."""
    f = os.environ.get("SAMPLE_ID_FILE")
    return Path(f) if f else data_root() / "meta" / "sample_ids.txt"


def min_id_len() -> int:
    """MIN_ID_LEN_FOR_SUBSTRING: IDs at least this long are also found inside other strings (default 4)."""
    return int(os.environ.get("MIN_ID_LEN_FOR_SUBSTRING", "4"))


def min_cell() -> int:
    """MIN_CELL: counts below this are suppressed (default 5)."""
    return int(os.environ.get("MIN_CELL", "5"))


def id_columns() -> frozenset:
    """ID_COLUMNS: column names always treated as ID columns, comma-separated, any case."""
    return frozenset(c.strip().lower() for c in os.environ.get(
        "ID_COLUMNS", "sample_id,subject_id,participant_id,iid,fid,id").split(",") if c.strip())


class SettingError(RuntimeError):
    """A setting is invalid; the component must not start."""


class MissingSetting(SettingError):
    """A required setting is not set; the component must not start."""


PROFILE_MISSING = (
    "PRIVACY_PROFILE is not set. Set it to your cohort's column rules on top of the base rules, e.g. "
    "PRIVACY_PROFILE=/app/profiles/radc-rosmap/privacy_rules.toml, or to PRIVACY_PROFILE=none to use only the base "
    "rules (airlock_core/privacy_rules.toml). It is required so that a site cannot lose its own rules by leaving "
    "it out. See docs/configuration.md.")


def privacy_rules_files() -> list[Path]:
    """PRIVACY_RULES_FILE (the base, default airlock_core/privacy_rules.toml), then each file in PRIVACY_PROFILE
    (comma-separated) on top of it. PRIVACY_PROFILE is required: "none" means the base rules only; unset or empty
    raises MissingSetting."""
    base = Path(os.environ.get("PRIVACY_RULES_FILE", str(CORE_DIR / "privacy_rules.toml")))
    entries = [p.strip() for p in os.environ.get("PRIVACY_PROFILE", "").split(",") if p.strip()]
    if not entries:
        raise MissingSetting(PROFILE_MISSING)
    if any(e.lower() == "none" for e in entries):
        if len(entries) > 1:
            raise MissingSetting("PRIVACY_PROFILE is 'none' together with files; give either 'none' or the files.")
        return [base]
    return [base, *(Path(e) for e in entries)]


# Release thresholds of analysis airlocks (airlock-questions). Each is a floor or a ceiling: a site may make it
# stricter, never looser. The count thresholds guard against an estimate made from a handful of people (a binary
# exposure level, an X x S cell, events or non-events, an ordinal level); they are not a privacy guarantee and do
# not cover continuous exposures. See docs/airlock-questions-plan.md, section 9.
ANALYSIS_FLOORS = {   # key: (environment variable, default and lowest allowed value)
    "min_cell": ("QUESTIONS_MIN_CELL", 10),
    "min_n_model": ("QUESTIONS_MIN_N", 50),
    "min_ordinal_level": ("QUESTIONS_MIN_ORDINAL_LEVEL", 5),
}
ANALYSIS_CEILINGS = {  # key: (environment variable, default and highest allowed value)
    "digit_run": ("DIGIT_RUN", 6),             # this many digits in a row (outside hash columns) withholds a row
    "message_length": ("MESSAGE_LENGTH", 160),  # sanitized messages are cut here
}


def _int_setting(var: str, default: int) -> int:
    raw = os.environ.get(var, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise SettingError(f"{var} must be a whole number, not {raw!r}.") from None
    if value < 1:
        raise SettingError(f"{var} must be at least 1.")
    return value


STATS_MIN_N_FLOOR = 50


def stats_min_n() -> int:
    """Minimum support for numeric distributions from airlock-stats."""
    n = _int_setting("STATS_MIN_N", STATS_MIN_N_FLOOR)
    if n < STATS_MIN_N_FLOOR:
        raise SettingError(f"STATS_MIN_N must be at least {STATS_MIN_N_FLOOR}.")
    return n


def analysis_rules() -> dict:
    """The release thresholds of an analysis airlock, with rules_hash: the SHA-256 over these values and the
    contents of the privacy rule files, so a cached result is never reused under other rules.
    Raises SettingError when a threshold is set looser than allowed, MissingSetting without PRIVACY_PROFILE."""
    rules = {}
    for key, (var, floor) in ANALYSIS_FLOORS.items():
        rules[key] = _int_setting(var, floor)
        if rules[key] < floor:
            raise SettingError(f"{var}={rules[key]} is below the lowest allowed value {floor}; "
                               "it may only be raised.")
    for key, (var, ceiling) in ANALYSIS_CEILINGS.items():
        rules[key] = _int_setting(var, ceiling)
        if rules[key] > ceiling:
            raise SettingError(f"{var}={rules[key]} is above the highest allowed value {ceiling}; "
                               "it may only be lowered.")
    h = hashlib.sha256(json.dumps(rules, sort_keys=True).encode())
    for f in privacy_rules_files():
        h.update(b"\0" + str(f.name).encode() + b"\0")
        h.update(f.read_bytes() if f.is_file() else b"<missing>")
    rules["rules_hash"] = h.hexdigest()
    return rules
