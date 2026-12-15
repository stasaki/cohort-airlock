"""The disclosure-control decisions have not changed: the current code against a recording.

tests/equivalence/harness.py runs every fixture in tests/data and a seeded set of edge cases (ID-like strings,
digit runs, small cells, ages above 89, dates, geography, per-person tables, free text) through the ID guard, the
column rules (base + the radc-rosmap profile), the final output check, every airlock-stats tool, the export, the
omics sidecar staleness check, the runner log check, the inventory and pseudo-IDs. tests/equivalence/expected_decisions.json.gz holds the decisions,
checked against the code this repository started from: identical or stricter, none looser (see README.md there).

If a change is meant to alter decisions, rerun the harness, review every changed decision, and replace the
recording in the same commit:
    python -I tests/equivalence/harness.py new /tmp/eq /tmp/eq.json tests/data \\
      --rules airlock_core/privacy_rules.toml --rules config/profiles/radc-rosmap/privacy_rules.toml \\
      --path . --path airlock-stats
"""

import gzip
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EQ = ROOT / "tests" / "equivalence"


def test_decisions_match_the_recording(tmp_path):
    out = tmp_path / "decisions.json"
    r = subprocess.run(
        [sys.executable, "-I", str(EQ / "harness.py"), "new", str(tmp_path / "work"), str(out),
         str(ROOT / "tests" / "data"),
         "--rules", str(ROOT / "airlock_core" / "privacy_rules.toml"),
         "--rules", str(ROOT / "config" / "profiles" / "radc-rosmap" / "privacy_rules.toml"),
         "--path", str(ROOT), "--path", str(ROOT / "airlock-stats")],
        capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-2000:]
    got = json.loads(out.read_text())
    expected = json.loads(gzip.decompress((EQ / "expected_decisions.json.gz").read_bytes()))
    missing = sorted(expected.keys() - got.keys())
    extra = sorted(got.keys() - expected.keys())
    changed = sorted(k for k in expected.keys() & got.keys() if expected[k] != got[k])
    assert not (missing or extra or changed), (
        f"{len(changed)} decisions changed, {len(missing)} missing, {len(extra)} new; first changed: "
        + "; ".join(f"{k[:100]!r}: {expected[k][:150]!r} -> {got[k][:150]!r}" for k in changed[:3]))
