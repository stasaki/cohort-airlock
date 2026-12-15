#!/usr/bin/env bash
# Score the demo agent's findings against the answer key, after exporting the project's ledger.
#   demo/score.sh [--dir DIR]
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DEMO=${DEMO_DIR:-$HOME/cohort-airlock-demo}
[[ ${1:-} == --dir ]] && DEMO=${2:?--dir needs a folder}
[[ -f $DEMO/.cohort-airlock-demo ]] || { echo "demo: $DEMO is not a demo folder" >&2; exit 1; }
"$DEMO/lab" questions ledger airlock-demo >/dev/null 2>&1 || true
exec python3 "$REPO/demo/score.py" "$DEMO"
