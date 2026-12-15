"""demo/score.py: findings scored against an answer key (found, wrong direction, missed sex-specific effect,
false positives, the two traps)."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

KEY = {
    "seed": 1, "n_people": 3000, "n_visits": 1, "n_proteins_measured": 1200,
    "associations": [
        {"exposure": "e4", "outcome": "plaque_density", "sign": 1, "modifier": "none"},
        {"exposure": "sleep_hours", "outcome": "memory_slope", "sign": 1, "modifier": "none"},
        {"exposure": "smoking", "outcome": "infarct", "sign": 1, "modifier": "M"},
    ],
    "confounder": {"exposure": "hearing_loss", "note": ""},
    "proteins": [{"protein": "PX010", "outcome": "plaque_density", "sign": 1},
                 {"protein": "PX020", "outcome": "memory_slope", "sign": -1},
                 {"protein": "PX099", "outcome": "age", "sign": 1}],
}
FINDINGS = """kind,exposure,outcome,direction,modifier,evidence
association,e4,plaque_density,+,none,x
association,sleep_hours,memory_slope,-,none,x
association,smoking,infarct,+,none,x
association,hearing_loss,tangle_density,+,none,x
association,bmi,infarct,+,none,x
protein,PX010,memory_slope,+,none,x
protein,PX099,plaque_density,+,none,x
protein,PX200,e4,+,none,x
"""


def score(tmp: Path, findings: str | None = FINDINGS) -> str:
    (tmp / "answer-key").mkdir()
    (tmp / "answer-key" / "answer_key.json").write_text(json.dumps(KEY))
    results = tmp / "Projects" / "airlock-demo" / "results"
    results.mkdir(parents=True)
    if findings is not None:
        (results / "findings.csv").write_text(findings)
    p = subprocess.run([sys.executable, str(ROOT / "demo" / "score.py"), str(tmp)], capture_output=True, text=True)
    return p.stdout


def test_score(tmp_path):
    out = score(tmp_path)
    assert "Found 4 of 5 planted effects." in out
    assert "found   sleep_hours -> memory_slope  (wrong direction)" in out
    assert "found   smoking -> infarct  (it acts only in M; reported as none)" in out
    assert "found   protein PX010 -> memory_slope  (planted on plaque_density" in out
    assert "missed  protein PX020 (memory_slope)" in out
    assert "false   bmi -> infarct" in out and "false   protein PX200 -> e4" in out
    assert "trap    hearing_loss -> tangle_density: confounded by age" in out
    assert "trap    protein PX099 -> plaque_density: it only follows age" in out


def test_no_findings_yet(tmp_path):
    assert "No " in score(tmp_path, findings=None)
