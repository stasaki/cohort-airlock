"""Score the demo agent's findings (Projects/airlock-demo/results/findings.csv) against the answer key.

    python3 demo/score.py DEMO_DIR

Prints what was found, missed, reported wrongly, and which traps caught the agent: the confounded exposure
(associations that vanish after age adjustment) and the protein that only follows age. Standard library only.
"""

import csv
import json
import sys
from pathlib import Path

PROJECT = "airlock-demo"


def norm_dir(d: str) -> int:
    d = d.strip().lower()
    return 1 if d in {"+", "up", "positive", "higher", "1"} else -1 if d in {"-", "down", "negative", "lower", "-1"} else 0


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    demo = Path(argv[1])
    key = json.loads((demo / "answer-key" / "answer_key.json").read_text())
    findings_file = demo / "Projects" / PROJECT / "results" / "findings.csv"
    if not findings_file.is_file():
        print(f"No {findings_file} yet: the agent writes its conclusions there (TASK.md, step 4).")
        return 1
    with findings_file.open(newline="") as f:
        rows = [{k.strip().lower(): (v or "").strip() for k, v in r.items() if k} for r in csv.DictReader(f)]

    truth = {(a["exposure"], a["outcome"]): a for a in key["associations"]}
    confounder = key["confounder"]["exposure"]
    signal = {p["protein"]: p for p in key["proteins"] if p["outcome"] != "age"}
    age_protein = next(p["protein"] for p in key["proteins"] if p["outcome"] == "age")

    lines, found, false, traps = [], set(), [], []
    for r in rows:
        kind, x, y = r.get("kind", "").lower(), r.get("exposure", ""), r.get("outcome", "")
        sign, mod = norm_dir(r.get("direction", "")), (r.get("modifier") or "none").upper().replace("NONE", "none")
        if kind == "association":
            t = truth.get((x, y))
            if t is None:
                if x == confounder:
                    traps.append(f"{x} -> {y}: confounded by age (it vanishes after age adjustment)")
                else:
                    false.append(f"{x} -> {y}")
                continue
            note = "" if sign == t["sign"] else "  (wrong direction)"
            if t["modifier"] != "none":
                note += "" if mod == t["modifier"] else f"  (it acts only in {t['modifier']}; reported as {mod})"
            elif mod != "none":
                note += f"  (it acts in both sexes; reported as {mod} only)"
            found.add((x, y))
            lines.append(f"  found   {x} -> {y}{note}")
        elif kind == "protein":
            if x in signal:
                found.add(("protein", x))
                main_outcome = signal[x]["outcome"]
                extra = "" if y == main_outcome else f"  (planted on {main_outcome}; {y} follows from it)"
                lines.append(f"  found   protein {x} -> {y}{extra}")
            elif x == age_protein:
                traps.append(f"protein {x} -> {y}: it only follows age")
            else:
                false.append(f"protein {x} -> {y}")
        else:
            false.append(f"unreadable row: {r}")

    missed = [f"{a['exposure']} -> {a['outcome']}" + (f" (only in {a['modifier']})" if a["modifier"] != "none" else "")
              for a in key["associations"] if (a["exposure"], a["outcome"]) not in found]
    missed += [f"protein {p} ({v['outcome']})" for p, v in signal.items() if ("protein", p) not in found]
    total = len(key["associations"]) + len(signal)

    print(f"Demo cohort, seed {key['seed']}: {key['n_people']} people, {key['n_proteins_measured']} with proteins.\n")
    print(f"Found {len(found)} of {total} planted effects.")
    print("\n".join(lines) or "  (none)")
    print(f"\nMissed ({len(missed)}):")
    print("\n".join(f"  missed  {m}" for m in missed) or "  (none)")
    print(f"\nReported but not planted ({len(false)}):")
    print("\n".join(f"  false   {m}" for m in false) or "  (none)")
    print(f"\nTraps ({len(traps)}):")
    print("\n".join(f"  trap    {m}" for m in traps) or "  (none: the confounder and the age-only protein were left out)")
    print(f"\nThe planted confounder was {confounder}; the age-only protein was {age_protein}.")
    ledger = demo / "Projects" / PROJECT / "results" / "ledger"
    if ledger.is_dir():
        n = sum(len(json.loads(f.read_text()).get("entries", [])) for f in ledger.glob("*.json"))
        print(f"Questions in the exported ledger: {n} (FDR is adjusted over every one of them).")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
