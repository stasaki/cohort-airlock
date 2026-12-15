#!/usr/bin/env bash
# Set up and start the cohort-airlock demo: a synthetic cohort behind airlock-questions, and a project
# "airlock-demo" whose agent has to find what is in the data on its own, without seeing a single row.
#
#   demo/up.sh [--dir DIR] [--seed N] [--agents "claude codex"] [--interactive | --autonomous] [--rebuild]
#
# Autonomous (the default): the agent has airlock-questions only and works alone. --interactive adds
# airlock-stats and the runner (the agent writes code, you run it with lab run), with the task for that mode;
# --autonomous switches back. --rebuild rebuilds the server images (after a change to the repository).
#
# Everything lives in DIR (default ~/cohort-airlock-demo): Data/ (the "real" data), Projects/airlock-demo/, the lab
# state (agent logins, logs, ledger) and the answer key. Containers, networks and images have demo names of their
# own, so the demo runs next to a lab that uses lab.sh on the same host without touching it.
# Run it again to start the servers after a reboot. demo/down.sh stops it; demo/down.sh --purge removes DIR too.
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
DEMO=${DEMO_DIR:-$HOME/cohort-airlock-demo}
SEED="" AGENTS_LIST="claude" MODE="" REBUILD=0
PROJECT=airlock-demo
die() { echo "demo: $*" >&2; exit 1; }
while [[ $# -gt 0 ]]; do
  case $1 in
    --dir) DEMO=${2:?--dir needs a folder}; shift 2 ;;
    --seed) SEED=${2:?--seed needs a number}; shift 2 ;;
    --agents) AGENTS_LIST=${2:?--agents needs a list, e.g. "claude codex"}; shift 2 ;;
    --interactive) MODE=interactive; shift ;;
    --autonomous) MODE=autonomous; shift ;;
    --rebuild) REBUILD=1; shift ;;
    -h|--help) sed -n '2,15p' "$0"; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done
[[ -z $SEED || $SEED =~ ^[0-9]+$ ]] || die "--seed takes a whole number"
command -v podman >/dev/null || die "podman is needed (rootless Podman 4.6 or newer)"
mkdir -p "$(dirname "$DEMO")"
DEMO=$(cd "$(dirname "$DEMO")" && pwd)/$(basename "$DEMO")
MARK="$DEMO/.cohort-airlock-demo"   # this folder is a demo folder
READY="$DEMO/.ready"                  # and its setup finished
[[ ! -e $DEMO || -f $MARK ]] || die "$DEMO exists and is not a demo folder; give another one with --dir"
LAB="$DEMO/lab"

if [[ ! -f $READY ]]; then
  mkdir -p "$DEMO"/{Data,Projects,Resource,state,answer-key}
  chmod 700 "$DEMO/answer-key" "$DEMO/state"
  touch "$MARK"
  # The seed stays in the answer key's folder, which no container of the demo's agent can see.
  if [[ -f $DEMO/answer-key/seed ]]; then
    [[ -z $SEED || $SEED == "$(cat "$DEMO/answer-key/seed")" ]] || die "$DEMO was started with another seed"
    SEED=$(cat "$DEMO/answer-key/seed")
  else
    [[ -n $SEED ]] || SEED=$(( $(od -An -N3 -tu4 /dev/urandom | tr -d ' ') % 1000000 ))
    echo "$SEED" > "$DEMO/answer-key/seed"
  fi

  [[ -f $DEMO/site.env ]] || cat > "$DEMO/site.env" <<EOF
# Settings of the cohort-airlock demo (written by demo/up.sh). Every name differs from lab.sh's defaults.
DATA_DIR=$DEMO/Data
PROJECTS_DIR=$DEMO/Projects
RESOURCE_DIR=$DEMO/Resource
LAB_STATE_DIR=$DEMO/state
PRIVACY_PROFILE=none
LAB_AGENTS="$AGENTS_LIST"
STATS_NAME=demo-airlock-stats
STATS_IMAGE=localhost/airlock-demo-stats:latest
STATS_NET=demo-airlock-net
STATS_NET_SUBNET=10.89.77.0/24
STATS_IP=10.89.77.10
QUESTIONS_NAME=demo-airlock-questions
QUESTIONS_IMAGE=localhost/airlock-demo-questions:latest
QUESTIONS_NET=demo-airlock-questions-net
QUESTIONS_NET_SUBNET=10.89.78.0/24
QUESTIONS_IP=10.89.78.11
QUESTIONS_REGISTRY=/data/meta/registries/demo_v1.json
QUESTIONS_SOURCE_DIR=/data/Phenotype/Demo
QUESTIONS_SOURCE_FILES=proteins=../../Proteomics/DemoPanel/proteins.csv.gz
EOF
  cat > "$LAB" <<EOF
#!/bin/sh
# lab.sh with the demo's settings
LAB_ENV="$DEMO/site.env" exec "$REPO/runner/lab.sh" "\$@"
EOF
  chmod 755 "$LAB"

  echo "demo: building the server images (the first time takes a few minutes)"
  "$LAB" setup
  "$LAB" new "$PROJECT" >/dev/null
  P="$DEMO/Projects/$PROJECT"
  cp "$REPO/demo/project/Containerfile" "$P/Containerfile"

  echo "demo: making the synthetic cohort"
  podman run --rm --network none -v "$REPO/demo/cohort":/gen:ro -v "$DEMO/Data":/out/data \
    -v "$DEMO/answer-key":/out/key -v "$P/sample/data":/out/sample \
    localhost/airlock-demo-questions:latest Rscript --vanilla /gen/make_demo_cohort.R --seed "$SEED" \
    --data /out/data --key /out/key --sample /out/sample
  mkdir -p "$DEMO/Data/meta/registries"
  cp "$REPO/demo/registry/demo_v1.json" "$DEMO/Data/meta/registries/"
  cp "$REPO/demo/data/docs.txt" "$DEMO/Data/meta/docs.txt"
  cp "$REPO/demo/data/Phenotype-README.md" "$DEMO/Data/Phenotype/Demo/README.md"
  cp "$REPO/demo/data/Proteomics-README.md" "$DEMO/Data/Proteomics/DemoPanel/README.md"
  cp "$DEMO/Data/Phenotype/Demo/README.md" "$P/sample/data/Phenotype/Demo/README.md"
  cp "$DEMO/Data/Proteomics/DemoPanel/README.md" "$P/sample/data/Proteomics/DemoPanel/README.md"
  "$LAB" link "$PROJECT" Phenotype/Demo Proteomics/DemoPanel

  echo "demo: building the project's runner and agent images"
  "$LAB" build "$PROJECT"
  "$LAB" questions enable "$PROJECT"
  touch "$READY"
fi

# Migrate old demos to the separate questions network. The legacy demo mode file
# cannot grant interactive access.
if ! grep -q '^QUESTIONS_NET=' "$DEMO/site.env"; then
  cat >> "$DEMO/site.env" <<'EOF'

QUESTIONS_NET=demo-airlock-questions-net
QUESTIONS_NET_SUBNET=10.89.78.0/24
QUESTIONS_IP=10.89.78.11
EOF
  REBUILD=1
fi
[[ -n $MODE ]] || MODE=$("$LAB" mode "$PROJECT")
"$LAB" mode "$PROJECT" "--$MODE" >/dev/null
python3 -I "$REPO/demo/apply_mode.py" "$MODE" "$DEMO"

if [[ $REBUILD == 1 ]]; then
  echo "demo: rebuilding the server images"
  "$LAB" setup >/dev/null
  podman rm -f demo-airlock-stats demo-airlock-questions >/dev/null 2>&1 || true
fi
podman container exists demo-airlock-questions || "$LAB" questions up
if [[ $MODE == interactive ]]; then
  podman container exists demo-airlock-stats || "$LAB" stats up
else
  podman rm -f demo-airlock-stats >/dev/null 2>&1 || true   # not part of the autonomous mode
fi

echo
if [[ $MODE == autonomous ]]; then
  echo "The demo is ready (autonomous mode: the agent has airlock-questions only and works alone)."
  echo "Start the project's agent (the first time in this mode, log in to Claude inside it):"
  echo
  echo "  $LAB claude $PROJECT"
  echo
  echo "and tell it:  Read TASK.md and do the task on your own."
else
  echo "The demo is ready (interactive mode: airlock-stats, airlock-questions and the runner)."
  echo "Start the project's agent:"
  echo
  echo "  $LAB claude $PROJECT"
  echo
  echo "and tell it:  Read TASK.md and start."
  echo "When the agent asks you to run its code on the real data:  $LAB run $PROJECT -- <command>"
fi
echo "At the end:  $REPO/demo/score.sh --dir $DEMO"
echo "Stop:        $REPO/demo/down.sh --dir $DEMO   (--purge removes $DEMO too)"
