import os
import subprocess
import sys
from pathlib import Path

import pytest

import server


def test_refuses_writable_data_root(tmp_path):
    with pytest.raises(SystemExit):
        server._refuse_if_writable(tmp_path)
    assert list(tmp_path.iterdir()) == []  # the probe leaves nothing behind


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write to directories regardless of mode")
def test_accepts_read_only_data_root(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o555)
    try:
        server._refuse_if_writable(data)  # must not raise
    finally:
        data.chmod(0o755)


def _import(module: str, **env) -> subprocess.CompletedProcess:
    root = Path(__file__).resolve().parents[1]
    e = {k: v for k, v in os.environ.items() if k != "PRIVACY_PROFILE"} | env
    e["PYTHONPATH"] = f"{root}{os.pathsep}{root / 'airlock-stats'}"
    return subprocess.run([sys.executable, "-c", f"import {module}"], env=e, capture_output=True, text=True)


@pytest.mark.parametrize("module", ["server", "export"])
def test_refuses_to_start_without_privacy_profile(module):
    r = _import(module)
    assert r.returncode != 0
    assert "Refusing to start: PRIVACY_PROFILE is not set" in r.stderr and "PRIVACY_PROFILE=none" in r.stderr


def test_refuses_to_start_with_a_missing_profile_file():
    r = _import("server", PRIVACY_PROFILE="/app/profiles/no-such-profile.toml")
    assert r.returncode != 0
    assert "Refusing to start: privacy rules file not found: /app/profiles/no-such-profile.toml" in r.stderr


def test_starts_with_privacy_profile_none_or_a_profile():
    radc = Path(__file__).resolve().parents[1] / "config" / "profiles" / "radc-rosmap" / "privacy_rules.toml"
    for value in ["none", str(radc)]:
        r = _import("server", PRIVACY_PROFILE=value)
        assert r.returncode == 0, r.stderr


def test_startup_message_names_the_rules_and_id_columns():
    msg = server.startup_message()
    assert "privacy_rules.toml" in msg and "ID columns" in msg and "sample_id" in msg


@pytest.mark.parametrize("value", ["0", "49", "NaN"])
def test_refuses_weakened_or_invalid_numeric_floor(value):
    r = _import("server", PRIVACY_PROFILE="none", STATS_MIN_N=value)
    assert r.returncode != 0 and "Refusing to start: STATS_MIN_N" in r.stderr
