#!/usr/bin/env bash
# lab.sh: run the shared airlock-stats server and per-project agent/runner containers with rootless Podman.
# Settings: config/site.env (copy config/site.env.example), or the file named by LAB_ENV.
#
#   lab.sh method new <id> [--from TEMPLATE]   create a local R draft under ./method-drafts/
#   lab.sh method build|dev <id>|test <id>     synthetic development only, independent of site.env
#   lab.sh method qualify <id> [--profile ID]   statistical simulation in isolated containers
#   lab.sh method audit <id> --help             qualification and two independent external reviews
#   lab.sh setup                      create the internal network, build the airlock-stats image (and the
#                                     airlock-questions image when QUESTIONS_REGISTRY is set)
#   lab.sh stats up|down|restart|status|logs  the shared airlock-stats container
#   lab.sh questions build|up|down|restart|status|logs  the shared airlock-questions container (pre-specified
#                                     association analyses on the cohort in QUESTIONS_REGISTRY)
#   lab.sh questions enable <project> give <project> its airlock-questions token and MCP configuration; the
#                                     token reaches only that project's agent containers (environment variable)
#   lab.sh questions disable <project>  revoke it
#   lab.sh questions ledger <project> [FAMILY...]  write the project's families (questions, released rows,
#                                     fdr) to Projects/<project>/results/ledger/
#   lab.sh mode <project> [--autonomous|--interactive|--history]   host-only policy and audit history
#   lab.sh new <project> [--autonomous|--interactive]   default autonomous. Create Projects/<project> (Containerfile, .mcp.json, AGENTS.md, CLAUDE.md,
#                                     src/, sample/{data,processed,summary}, results/) and Data/projects/<project>
#                                     (data/, processed/, summary/, logs/)
#   lab.sh link <project> <path>...   link shared data (Data-relative, e.g. Proteomics/Dataset1) into
#                                     Data/projects/<project>/data/<path>; relative links, so they work on the host
#                                     and under /data in the runner. Another project's outputs work too:
#                                     projects/<other>/processed/<folder> (or summary/)
#   lab.sh build <project>            build <project>'s runner image, and an agent image on top of it
#   lab.sh update <project>...        rebuild only the agent image, without the build cache, so it gets the latest
#                                     Claude Code, Codex, Antigravity CLI and gh (the runner image is unchanged);
#                                     running agents keep the old image until they are restarted
#   Interactive terminals check the selected tool for updates (LAB_CHECK_UPDATES=0 to skip).
#   lab.sh claude <project> [--ro] [--own-only] [--gpus 0,1|all] [--secret id=FILE]... [args]
#                                     start Claude Code for <project>: Projects/<project> read-write, the other
#                                     projects read-only under /projects, Resource read-only;
#                                     --ro: its own folder is read-only too (for a reviewer);
#                                     --own-only: no other project mounted;
#                                     --gpus: GPUs for testing code on the dummy data (e.g. TabPFN)
#                                     --secret id=FILE: an API key at /run/secrets/<id> (repeatable; the agent can
#                                     read it, so only keys you accept it seeing);
#                                     --secret github=FILE: a read-only GitHub token (fine-grained: Contents,
#                                     Metadata, Issues, Pull requests: read): git fetches github.com over HTTPS
#                                     with it (git@github.com: remotes too) and gh uses it; push is refused
#                                     lab options go first; args (e.g. --resume) go to the tool
#   lab.sh codex <project> [--ro] [--gpus ...] [args]   the same with Codex
#   lab.sh agy <project> [--ro] [--gpus ...] [args]     the same with Antigravity CLI
#                                     Several can run at once, also of the same tool; each image has all three,
#                                     so one agent can ask another for a review (e.g. codex exec, claude -p)
#   lab.sh run <project> [--gpus 0,1] [--write DIR]... [--raw] -- <command...>
#                                     run <command> in <project>'s runner (no network, real data); --write makes
#                                     a folder in Data writable too (e.g. Transcriptome/Transcriptome1/processed).
#                                     PROJECT_DATA=/data/projects/<project>; code reads its paths from it and
#                                     falls back to sample/ (dummy data) when it is not set, as in the agents
#   lab.sh export <project> [DIR...]  copy summary/ (or the given folders in it) to Projects/<project>/results/:
#                                     only files read_summary would return (IDs, privacy rules); nothing is
#                                     deleted there. E.g. a variant list the project's Claude sends to an API
#   lab.sh rstudio build|up|down      the general RStudio for people: Projects, Data, Resource read-write
#                                     (a file browser for the server); no coding agents
#   lab.sh rstudio <project> [--data] [--gpus 0,1] | <project> down
#                                     RStudio on <project>'s runner image: Projects/<project>, Resource; --data adds
#                                     the real data as in lab.sh run (PROJECT_DATA set); without it, dummy data only
#   lab.sh inventory [--skip NAME] [--no-skip] [DIR...]
#                                     list files (Projects and Data by default) with sample IDs masked, for
#                                     restructuring or auditing; give the masked list to Claude
#   lab.sh classify <inventory dir>   label the inventory's files (rules, then a local LLM on its server's
#                                     internal network; LOCAL_LLM_* settings)
#   lab.sh resources                  list Resource datasets (version, date, URL) and check their SOURCE.toml
#   lab.sh status                     containers and networks
#
# Folders:
#   Data      individual-level data, including controlled-access "public" data (dbGaP, EGA, UK Biobank, ...);
#             datasets (e.g. Transcriptome/Transcriptome1/{raw,processed}) and projects/<project>/{data,processed,
#             summary,logs}
#   Resource  only data anyone can download without an application, and things built from it; each dataset
#             folder has a SOURCE.toml with access = "open" (see SOURCE.toml.example)
#   Projects  code, dummy data, and results that came through the export
#
# Who sees what:
#   airlock-stats  Data (read-only), Resource (read-only, e.g. CRAM references), its call logs; internal network only
#   airlock-questions  Data (read-only), its state (ledger, cache, call logs, token hashes); internal network only
#   agents     claude, codex, agy: Projects/<project> at /projects/<project> (read-write), the other projects
#              under /projects (read-only; --own-only: none), Resource (read-only),
#              one HOME per project and mode. Autonomous: own project only, questions network + internet.
#              Interactive also joins the stats network and can see other projects;
#              no claude.ai connectors (Drive, Gmail, ...: a way around the airlocks) in Claude Code; airlock-questions
#              for claude and codex only (agy does not expand the token variable in its MCP headers)
#   runner     Data and Resource (read-only), Data/projects/<project> (writable, except data/),
#              Projects/<project> (read-only); no network
#   rstudio    people only (no agents): the general one sees everything read-write; a project one sees its
#              project, Resource, and with --data the same data as the runner; internet; localhost port + password
#
# Podman with the CNI network backend (common with Podman 4) has no DNS on internal networks, so airlock-stats
# gets a fixed IP (STATS_IP) and the agent containers map its name (STATS_NAME) to it with --add-host. This
# works with the netavark backend too.
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)   # runner/
REPO=$(dirname "$HERE")                               # the cohort-airlock repository

die() { echo "lab: $*" >&2; exit 1; }

# The method SDK has no site, project, data or server configuration.
if [[ ${1:-} == method ]]; then
  shift
  exec python3 -I "$REPO/method-sdk/cli.py" "$@"
fi

ENV_FILE=${LAB_ENV:-$REPO/config/site.env}
[[ -f $ENV_FILE ]] || die "no $ENV_FILE: copy config/site.env.example to config/site.env and set the paths"
# shellcheck source=/dev/null
source "$ENV_FILE"
: "${DATA_DIR:?set DATA_DIR in $ENV_FILE}" "${PROJECTS_DIR:?set PROJECTS_DIR in $ENV_FILE}"
: "${RESOURCE_DIR:?set RESOURCE_DIR in $ENV_FILE}"
DATA_DIR=${DATA_DIR%/} PROJECTS_DIR=${PROJECTS_DIR%/} RESOURCE_DIR=${RESOURCE_DIR%/}
LAB_STATE_DIR=${LAB_STATE_DIR:-$HOME/.local/share/lab}
STATS_LOG_DIR=${STATS_LOG_DIR:-$LAB_STATE_DIR/airlock-stats-logs}
STATS_NAME=${STATS_NAME:-airlock-stats}        # container name, and the host name agents use to reach it
STATS_NET=${STATS_NET:-airlock-net}
STATS_NET_SUBNET=${STATS_NET_SUBNET:-10.89.50.0/24}
STATS_IP=${STATS_IP:-10.89.50.10}
STATS_IMAGE=${STATS_IMAGE:-localhost/airlock-stats:latest}
STATS_CONTAINER=$STATS_NAME
STATS_URL="http://$STATS_NAME:8000/mcp"
QUESTIONS_NAME=${QUESTIONS_NAME:-airlock-questions}
QUESTIONS_NET=${QUESTIONS_NET:-airlock-questions-net}
QUESTIONS_NET_SUBNET=${QUESTIONS_NET_SUBNET:-10.89.51.0/24}
QUESTIONS_IP=${QUESTIONS_IP:-10.89.51.11}
[[ $QUESTIONS_NET != "$STATS_NET" && $QUESTIONS_IP != "$STATS_IP" ]] || die "questions and stats need separate networks and addresses"
STATS_ACCESS=$LAB_STATE_DIR/stats-access
QUESTIONS_IMAGE=${QUESTIONS_IMAGE:-localhost/airlock-questions:latest}
QUESTIONS_STATE=${QUESTIONS_STATE:-$LAB_STATE_DIR/airlock-questions}   # ledger, cache, call logs, token hashes
QUESTIONS_TOKENS=$LAB_STATE_DIR/questions-tokens   # each project's token, for its agent containers only
QUESTIONS_URL="http://$QUESTIONS_NAME:8000/mcp"

# Settings of the airlock-stats image that a site may change (see docs/configuration.md). Passed to every
# container of that image, so the server, the export and the checks apply the same rules.
STATS_SETTINGS="TZ ID_COLUMNS MIN_CELL STATS_MIN_N MIN_ID_LEN_FOR_SUBSTRING PRIVACY_PROFILE MAX_FILE_MB MAX_DOC_MB MAX_SUMMARY_MB
  MAX_CHECKSUM_GB MAX_RETURN_CHARS CRAM_REFERENCE"
stats_env() {  # -e options for the settings above that are set, in the array STATS_ENV
  [[ -n ${PRIVACY_PROFILE:-} ]] || die "PRIVACY_PROFILE is not set in $ENV_FILE. Set it to your cohort's profile \
(e.g. /app/profiles/radc-rosmap/privacy_rules.toml) or to 'none' for the base rules only (docs/configuration.md)."
  STATS_ENV=(); local v
  for v in $STATS_SETTINGS; do [[ -n ${!v:-} ]] && STATS_ENV+=(-e "$v=${!v}"); done
  return 0
}

# Settings of the airlock-questions image (besides the airlock-stats ones above, which it applies too).
QUESTIONS_SETTINGS="QUESTIONS_REGISTRY QUESTIONS_SOURCE_DIR QUESTIONS_SOURCE_FILES QUESTIONS_TIMEOUT
  QUESTIONS_SCAN_TIMEOUT QUESTIONS_CACHE_DAYS QUESTIONS_MIN_CELL QUESTIONS_MIN_N QUESTIONS_MIN_ORDINAL_LEVEL DIGIT_RUN MESSAGE_LENGTH"
questions_env() {  # -e options for the airlock-questions image, in the array QUESTIONS_ENV
  [[ -n ${QUESTIONS_REGISTRY:-} ]] || die "QUESTIONS_REGISTRY is not set in $ENV_FILE: the cohort's registry, a \
container path (e.g. /app/registries/toy_v0.json, or /data/meta/registry.json); see docs/configuration.md."
  stats_env
  QUESTIONS_ENV=(${STATS_ENV[@]+"${STATS_ENV[@]}"}); local v
  for v in $QUESTIONS_SETTINGS; do [[ -n ${!v:-} ]] && QUESTIONS_ENV+=(-e "$v=${!v}"); done
  return 0
}

real() {  # absolute path with symlinks resolved, even if it does not exist yet (GNU realpath -m, or Python)
  realpath -m -- "$1" 2>/dev/null || python3 -I -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$1"
}
inside() { [[ $(real "$1")/ == "$(real "$2")"/* ]]; }   # is $1 inside (or equal to) $2?

check_layout() {
  python3 -I - "$DATA_DIR" "$PROJECTS_DIR" "$RESOURCE_DIR" "$LAB_STATE_DIR" "$STATS_LOG_DIR" "$QUESTIONS_STATE" "$ENV_FILE" "$REPO" <<'PY'
import sys
from pathlib import Path
data, projects, resource, state, logs, questions, settings, repo = [Path(v).resolve() for v in sys.argv[1:]]
for path in (settings, repo):
    for writable in (projects, state / "agent-homes"):
        if path == writable or writable in path.parents:
            sys.exit(f"lab: keep {path} outside agent-writable folders")
roots = [data, projects, resource, state]
for i, path in enumerate(roots):
    for other in roots[i + 1:]:
        if path == other or path in other.parents or other in path.parents:
            sys.exit(f"lab: Data, Projects, Resource and LAB_STATE_DIR must be separate: {path}, {other}")
for d in [logs, questions]:
    for visible in (projects, resource, state / "agent-homes"):
        if d == visible or visible in d.parents:
            sys.exit(f"lab: {d} must not be inside {visible}")
PY
}

# Every file in Resource must be under a dataset folder (not Resource itself) whose SOURCE.toml says
# access = "open". Writing that line is a deliberate step per dataset, so a controlled-access file copied
# into Resource by mistake stops `lab.sh claude` (and codex, agy) instead of becoming visible to an agent.
resource_problems() {  # prints up to 20 problems; nothing if Resource is fine
  local prune=(-path "$RESOURCE_DIR/README*" -prune -o) s
  while IFS= read -r s; do
    if grep -Eq '^[[:space:]]*access[[:space:]]*=[[:space:]]*"open"' "$s"; then
      prune+=(-path "$(dirname "$s")" -prune -o)
    else
      echo "$s: access is not \"open\""
    fi
  done < <(find "$RESOURCE_DIR" -mindepth 2 -name SOURCE.toml)
  { find "$RESOURCE_DIR" -mindepth 1 "${prune[@]}" -type f -print | head -20; } || true
}

check_resource() {
  [[ -d $RESOURCE_DIR ]] || die "no RESOURCE_DIR $RESOURCE_DIR"
  local bad s; bad=$(resource_problems)
  [[ -z $bad ]] && return 0
  echo "lab: Resource is only for data anyone can download without an application. Not covered by a" >&2
  echo "     SOURCE.toml with access = \"open\" (first 20):" >&2
  echo "$bad" | while IFS= read -r s; do echo "  Resource/${s#"$RESOURCE_DIR"/}"; done >&2
  die "add a SOURCE.toml (see runner/SOURCE.toml.example) to the dataset's folder, or move the data to DATA_DIR"
}

toml_field() { sed -nE "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*\"?([^\"#]*[^\"#[:space:]])\"?.*/\1/p" "$1" | head -1; }

cmd_resources() {  # for methods sections: what is in Resource, which version, from where, when
  [[ -d $RESOURCE_DIR ]] || die "no RESOURCE_DIR $RESOURCE_DIR"
  local s
  { printf 'dataset\tversion\tdownloaded\turl\n'
    find "$RESOURCE_DIR" -mindepth 2 -name SOURCE.toml | sort | while IFS= read -r s; do
      printf '%s\t%s\t%s\t%s\n' "$(dirname "${s#"$RESOURCE_DIR"/}")" "$(toml_field "$s" version)" \
        "$(toml_field "$s" downloaded)" "$(toml_field "$s" url)"
    done; } | column -t -s $'\t'
  check_resource
  echo "ok: every file in $RESOURCE_DIR is covered by an open-access SOURCE.toml"
}

lower() { tr '[:upper:]' '[:lower:]' <<<"$1"; }

project_dir() {
  [[ ${1:-} =~ ^[A-Za-z0-9][A-Za-z0-9_-]*$ ]] || die "project names use letters, digits, - and _"
  # image names must be lowercase, so two projects differing only in case would share images
  local d other; for d in "$PROJECTS_DIR"/*/; do
    other=$(basename "$d")
    [[ $other != "$1" && $(lower "$other") == "$(lower "$1")" ]] && die "project $1 differs from $other only in case"
  done
  [[ ! -L $PROJECTS_DIR/$1 ]] || die "project root must not be a symlink"
  echo "$PROJECTS_DIR/$1"
}

image() { echo "localhost/lab-$(lower "$1")-$2"; }   # <project> runner|agent (image names are lowercase)

need_project() {
  local p; p=$(project_dir "$1")
  [[ -d $p ]] || die "no project folder $p (run: lab.sh new $1)"
  echo "$p"
}

ensure_network() {  # name, then podman network create options
  podman network exists "$1" || podman network create "${@:2}" "$1" >/dev/null
}

cmd_setup() {
  check_layout
  mkdir -p "$STATS_LOG_DIR"
  ensure_network "$STATS_NET" --internal --subnet "$STATS_NET_SUBNET"
  ensure_network "$QUESTIONS_NET" --internal --subnet "$QUESTIONS_NET_SUBNET"
  podman build -t "$STATS_IMAGE" -f "$REPO/airlock-stats/Dockerfile" "$REPO"
  [[ -n ${QUESTIONS_REGISTRY:-} ]] && cmd_questions build
  if podman container exists "$STATS_CONTAINER"; then
    local running new
    running=$(podman container inspect -f '{{.Image}}' "$STATS_CONTAINER")
    new=$(podman image inspect -f '{{.Id}}' "$STATS_IMAGE")
    if [[ $running != "$new" ]]; then
      echo "setup done. $STATS_NAME is still running the old image: lab.sh stats restart"
    else
      echo "setup done. $STATS_NAME is running the current image."
    fi
  else
    echo "setup done. Start lab.sh questions up for autonomous analysis or lab.sh stats up for interactive work."
  fi
}

cmd_stats() {
  case ${1:-} in
    up)
      check_layout
      podman container exists "$STATS_CONTAINER" && die "$STATS_CONTAINER exists already (lab.sh stats down first)"
      stats_env
      [[ $(podman image inspect -f '{{index .Labels "airlock.stats.auth"}}/{{index .Labels "airlock.stats.numeric"}}' "$STATS_IMAGE") == project-v1/minimum-v1 ]] \
        || die "missing or outdated stats image: run lab.sh setup"
      mkdir -p -m 700 "$STATS_ACCESS"
      podman run -d --name "$STATS_CONTAINER" -v "$STATS_ACCESS":/stats-access:ro \
        --network "$STATS_NET" --ip "$STATS_IP" \
        --read-only --tmpfs /tmp --cap-drop all --security-opt no-new-privileges \
        -v "$DATA_DIR":/data:ro -v "$RESOURCE_DIR":/resource:ro -v "$STATS_LOG_DIR":/logs \
        -e "ALLOWED_HOSTS=$STATS_NAME:8000" ${STATS_ENV[@]+"${STATS_ENV[@]}"} "$STATS_IMAGE" >/dev/null
      sleep 3
      podman container inspect -f '{{.State.Running}}' "$STATS_CONTAINER" 2>/dev/null | grep -q true \
        || { podman logs --tail 20 "$STATS_CONTAINER"; die "$STATS_NAME did not start"; }
      echo "$STATS_NAME running at $STATS_URL ($STATS_IP on $STATS_NET)" ;;
    down) podman rm -f "$STATS_CONTAINER" >/dev/null && echo "$STATS_NAME stopped" ;;
    restart) podman rm -f "$STATS_CONTAINER" >/dev/null 2>&1 || true; cmd_stats up ;;
    status) podman ps -a --filter "name=^$STATS_CONTAINER\$" ;;
    logs) podman logs --tail "${2:-50}" "$STATS_CONTAINER" ;;
    *) die "usage: lab.sh stats up|down|restart|status|logs" ;;
  esac
}

cmd_questions() {
  case ${1:-} in
    build) podman build -t "$QUESTIONS_IMAGE" -f "$REPO/airlock-questions/Dockerfile" "$REPO" ;;
    up)
      check_layout
      podman container exists "$QUESTIONS_NAME" && die "$QUESTIONS_NAME exists already (lab.sh questions down first)"
      podman image exists "$QUESTIONS_IMAGE" || die "no image $QUESTIONS_IMAGE (run: lab.sh questions build)"
      questions_env
      mkdir -p "$QUESTIONS_STATE"
      chmod 700 "$QUESTIONS_STATE"   # aggregate results of the real data, and the token hashes
      ensure_network "$QUESTIONS_NET" --internal --subnet "$QUESTIONS_NET_SUBNET"
      podman run -d --name "$QUESTIONS_NAME" \
        --network "$QUESTIONS_NET" --ip "$QUESTIONS_IP" \
        --read-only --tmpfs /tmp --cap-drop all --security-opt no-new-privileges \
        -v "$DATA_DIR":/data:ro -v "$QUESTIONS_STATE":/state \
        -e "ALLOWED_HOSTS=$QUESTIONS_NAME:8000" ${QUESTIONS_ENV[@]+"${QUESTIONS_ENV[@]}"} "$QUESTIONS_IMAGE" >/dev/null
      sleep 4
      podman container inspect -f '{{.State.Running}}' "$QUESTIONS_NAME" 2>/dev/null | grep -q true \
        || { podman logs --tail 20 "$QUESTIONS_NAME"; die "$QUESTIONS_NAME did not start"; }
      echo "$QUESTIONS_NAME running at $QUESTIONS_URL ($QUESTIONS_IP on $QUESTIONS_NET)"
      echo "lab: each project needs its token once: lab.sh questions enable <project>" ;;
    down) podman rm -f "$QUESTIONS_NAME" >/dev/null && echo "$QUESTIONS_NAME stopped" ;;
    restart) podman rm -f "$QUESTIONS_NAME" >/dev/null 2>&1 || true; cmd_questions up ;;
    status) podman ps -a --filter "name=^$QUESTIONS_NAME\$" ;;
    logs) podman logs --tail "${2:-50}" "$QUESTIONS_NAME" ;;
    enable) questions_enable "${2:-}" ;;
    disable) questions_disable "${2:-}" ;;
    ledger) shift; questions_ledger "$@" ;;
    *) die "usage: lab.sh questions build|up|down|restart|status|logs|enable <project>|disable <project>|ledger <project> [FAMILY...]" ;;
  esac
}

# A project's token identifies it to airlock-questions (families belong to projects). Agents can read the other
# projects' folders in interactive mode. The token stays out of them: it stays in $QUESTIONS_TOKENS (host
# only), lab.sh passes it to that project's agent containers as AIRLOCK_QUESTIONS_TOKEN, and the MCP
# configurations only refer to the variable. The server keeps the token's hash (airlock_core/caller.py).
questions_enable() {
  local name=$1
  project_access "$name"
  podman image exists "$QUESTIONS_IMAGE" || die "no image $QUESTIONS_IMAGE (run: lab.sh questions build)"
  mkdir -p "$QUESTIONS_STATE" "$QUESTIONS_TOKENS"
  chmod 700 "$QUESTIONS_STATE" "$QUESTIONS_TOKENS"
  local token
  token=$(podman run --rm --network none --cap-drop all --security-opt no-new-privileges \
    -v "$QUESTIONS_STATE":/state "$QUESTIONS_IMAGE" python -W ignore::RuntimeWarning -m airlock_core.caller add /state/tokens "$name" 2>/dev/null) \
    || die "could not create a token for $name"
  (umask 077; printf '%s\n' "$token" > "$QUESTIONS_TOKENS/$name")
  configure_project "$name"
  echo "lab: $name can use airlock-questions (new token; agent containers started from now on get it)"
}

questions_disable() {
  local name=$1; project_access "$name"
  podman run --rm --network none --cap-drop all --security-opt no-new-privileges \
    -v "$QUESTIONS_STATE":/state "$QUESTIONS_IMAGE" python -W ignore::RuntimeWarning -m airlock_core.caller remove /state/tokens "$name"
  rm -f "$QUESTIONS_TOKENS/$name"
  configure_project "$name"
  echo "lab: $name's airlock-questions token is revoked"
}

# Policy lives on the host, never under a project or its writable agent HOME.
project_access() {  # project [read|new|set|history] [mode]
  check_layout
  need_project "$1" >/dev/null
  mkdir -p -m 700 "$LAB_STATE_DIR/modes"
  exec 9>>"$LAB_STATE_DIR/modes/$1.lock"
  PROJECT_MODE=$(python3 -I "$HERE/project_mode.py" "$LAB_STATE_DIR" "$1" "${2:-read}" "${3:-}" \
    "$PROJECTS_DIR" "$DATA_DIR" "$STATS_URL" "$QUESTIONS_URL")
  if [[ ${2:-read} != history ]]; then
    [[ $PROJECT_MODE == autonomous || $PROJECT_MODE == interactive ]] || die "invalid project mode"
    AGENT_HOME="$LAB_STATE_DIR/agent-homes/$1/$PROJECT_MODE"
  fi
}

interactive_only() {
  project_access "$1"
  [[ $PROJECT_MODE == interactive ]] || die "$1 is autonomous. This operation requires interactive mode."
}

cmd_mode() {
  [[ $# -ge 1 && $# -le 2 ]] || die "usage: lab.sh mode <project> [--autonomous|--interactive|--history]"
  case ${2:-} in
    "") project_access "$1" ;;
    --history) project_access "$1" history ;;
    --interactive|--autonomous)
      project_access "$1" set "${2#--}" ;;
    *) die "usage: lab.sh mode <project> [--autonomous|--interactive|--history]" ;;
  esac
  echo "$PROJECT_MODE"
}

configure_project() {
  local name=$1 p="$PROJECTS_DIR/$1" q=0
  [[ -f $QUESTIONS_TOKENS/$name ]] && q=1
  python3 -I "$HERE/configure_agent.py" "$p" "$AGENT_HOME" "$PROJECT_MODE" "$STATS_URL" "$QUESTIONS_URL" "$q" "$DATA_DIR" "$LAB_STATE_DIR"
}

questions_ledger() {  # <project> [FAMILY...]: the project's families -> Projects/<project>/results/ledger/
  local name=${1:-} p; p=$(need_project "$name"); shift || true
  [[ ! -L $p/results && ! -L $p/results/ledger ]] || die "ledger output must not follow symlinks"
  mkdir -p "$p/results/ledger"
  questions_env
  podman run --rm --network none --cap-drop all --security-opt no-new-privileges \
    -v "$DATA_DIR":/data:ro -v "$QUESTIONS_STATE":/state -v "$p/results/ledger":/out \
    ${QUESTIONS_ENV[@]+"${QUESTIONS_ENV[@]}"} "$QUESTIONS_IMAGE" python export_ledger.py "$name" /out "$@"
  echo "lab: written to $p/results/ledger/ (the project's agents see it; commit what should be kept)"
}

cmd_new() {
  local requested=--autonomous
  if [[ $# -ge 2 ]]; then requested=$2; fi
  [[ $# -ge 1 && $# -le 2 && ( $requested == --autonomous || $requested == --interactive ) ]] || die "usage: lab.sh new <project> [--autonomous|--interactive]"
  local name=${1:-} p; p=$(project_dir "$name")
  check_layout
  if [[ ! -d $p && -e $LAB_STATE_DIR/modes/$name.jsonl ]]; then die "project name has existing policy and history: $name"; fi
  local d="$DATA_DIR/projects/$name"
  [[ ! -L $p/sample ]] || die "sample is a symlink"
  mkdir -p "$p"/{src,results} "$p"/sample/{data,processed,summary} "$d"/{data,processed,summary,logs}
  [[ ! -L $p/Containerfile ]] || die "Containerfile is a symlink"
  [[ -f $p/Containerfile ]] || cp "$HERE/runner.Containerfile.example" "$p/Containerfile"
  project_access "$name" new "${requested#--}"
  echo "created $p (edit its Containerfile, then: lab.sh build $name)"
}

cmd_link() {  # link shared datasets into a project's data/ with the same relative path as in Data
  local name=${1:-}; shift || true
  [[ -n $name && $# -gt 0 ]] || die "usage: lab.sh link <project> <Data-relative path>..."
  project_dir "$name" >/dev/null
  local dest="$DATA_DIR/projects/$name/data" rel up missing=0
  [[ -d $dest ]] || die "no $dest (run: lab.sh new $name)"
  for rel in "$@"; do
    rel=${rel#"$DATA_DIR"/}; rel=${rel#/}; rel=${rel%/}
    case "/$rel/" in */../*|*/./*|//) die "$rel: give a plain path inside Data" ;; esac
    case $rel in meta|meta/*) die "$rel: meta/ holds the sample ID list and pseudo-ID maps" ;; esac
    # Another project's outputs are inputs too (e.g. a manuscript project reading an analysis project's results):
    # only its processed/ or summary/, which the runner can read under /data anyway.
    if [[ $rel == projects || $rel == projects/* ]]; then
      [[ $rel =~ ^projects/([^/]+)/(processed|summary)(/|$) ]] \
        || die "$rel: from projects/, link only another project's processed/ or summary/ (or a folder in them)"
      [[ ${BASH_REMATCH[1]} != "$name" ]] || die "$rel: this is $name's own folder"
    fi
    if [[ ! -e $DATA_DIR/$rel ]]; then echo "missing  $rel"; missing=1; continue; fi
    if [[ -L $dest/$rel ]]; then echo "exists   $rel"; continue; fi
    if [[ -e $dest/$rel ]]; then echo "skipped  $rel (data/$rel is a folder holding links below it)"; continue; fi
    inside "$DATA_DIR/$rel" "$DATA_DIR" \
      || echo "warning  $rel resolves outside Data, so the link will not work under /data in the runner"
    mkdir -p "$dest/$(dirname "$rel")"
    up=$(printf '../%.0s' $(seq 1 $(( $(tr -cd / <<<"$rel" | wc -c) + 3 ))))  # from data/<dirname> up to Data
    ln -s "$up$rel" "$dest/$rel"
    [[ -e $dest/$rel ]] || die "link $dest/$rel does not resolve"
    echo "linked   $rel"
  done
  return $missing
}

AGENTS="claude codex agy"

cmd_build() {
  local name=${1:-} p; p=$(need_project "$name")
  [[ -f $p/Containerfile ]] || die "no $p/Containerfile"
  # Build secrets (tokens for private packages or gated model downloads): visible to RUN --mount=type=secret
  # steps only, never stored in the image. GITHUB_TOKEN_FILE is short for LAB_BUILD_SECRETS="github_token=FILE".
  local secret=() s id src
  for s in ${GITHUB_TOKEN_FILE:+github_token=$GITHUB_TOKEN_FILE} ${LAB_BUILD_SECRETS:-}; do
    id=${s%%=*} src=${s#*=}
    [[ $s == *=* && $id =~ ^[A-Za-z0-9_-]+$ && -n $src ]] || die "build secrets are id=FILE entries, got: $s"
    src=${src/#\~/$HOME}
    [[ -f $src ]] || die "build secret $id: no file $src"
    secret+=(--secret "id=$id,src=$src")
  done
  podman build -t "$(image "$name" runner)" ${secret[@]+"${secret[@]}"} -f "$p/Containerfile" "$p"
  build_agent "$name"
}

build_agent() {  # <project> [podman build options]: the agent image on top of the project's runner image
  local name=$1; shift
  podman build "$@" -t "$(image "$name" agent)" --build-arg "BASE=$(image "$name" runner)" \
    --build-arg "AGENTS=${LAB_AGENTS:-$AGENTS}" -f "$HERE/agent.Containerfile" "$HERE"
}

# The agents are installed when the agent image is built, and they do not update themselves
# (DISABLE_AUTOUPDATER), so a plain build that reuses the cached install steps keeps the old versions.
cmd_update() {  # <project>...: the agent image again, without the build cache; the runner image is unchanged
  [[ $# -gt 0 ]] || die "usage: lab.sh update <project>..."
  local name
  for name in "$@"; do
    need_project "$name" >/dev/null
    podman image exists "$(image "$name" runner)" || die "no runner image for $name (run: lab.sh build $name)"
  done
  for name in "$@"; do
    build_agent "$name" --no-cache || return 1
    echo "lab: $(image "$name" agent):" >&2
    podman run --rm --network none --entrypoint sh "$(image "$name" agent)" -c \
      'for a in claude codex agy gh; do command -v "$a" >/dev/null || continue
         v=$(timeout 30 "$a" --version 2>/dev/null | head -1); echo "  $a ${v:-?}"; done' >&2 || true
    local running
    running=$(podman ps --filter "name=^lab-$name-(claude|codex|agy)(-[0-9]+)?\$" --format '{{.Names}}' | tr '\n' ' ')
    [[ -n ${running// } ]] && echo "lab: still on the old image until restarted: $running" >&2
  done
  return 0
}

offer_agent_update() {
  local tool=$1 name=$2 label versions answer arg
  shift 2
  [[ ${LAB_CHECK_UPDATES:-1} == 1 && -t 0 && -t 1 && -t 2 ]] || return 0
  case $tool in
    claude) label="Claude Code" ;;
    codex) label=Codex ;;
    agy) label="Antigravity CLI" ;;
  esac
  # Do not consume input intended for scripts, version probes or help.
  case "$tool:${1:-}" in
    codex:exec|codex:e|codex:review|*:version) return 0 ;;
  esac
  for arg in "$@"; do
    case "$tool:$arg" in
      *:-h|*:--help|*:-v|*:-V|*:--version|claude:-p|claude:--print|agy:-p|agy:--prompt) return 0 ;;
    esac
  done
  versions=$(python3 -I "$HERE/check_update.py" "$tool" "$(image "$name" agent)" "$LAB_STATE_DIR") || return 0
  [[ -n $versions ]] || return 0
  printf 'lab: %s %s available.\n' "$label" "$versions" >&2
  printf 'Update all configured agents and gh for %s now? [y/N] ' "$name" >&2
  IFS= read -r answer || return 0
  case "$answer" in
    y|Y|yes|YES|Yes)
      if ! (cmd_update "$name"); then
        echo "lab: update failed. Continuing with the existing agent image." >&2
      fi ;;
  esac
}

cmd_agent() {  # <tool> <project> [--ro] [--own-only] [--gpus LIST] [--secret id=FILE]... [args]: an agent for Projects/<project>
  local tool=$1 name=${2:-} p; p=$(need_project "$name"); shift 2
  local mode=rw gpus="" secrets=() s id src others=1 github=0
  while [[ $# -gt 0 ]]; do
    case $1 in
      --ro) mode=ro; shift ;;
      --own-only) others=0; shift ;;
      --gpus|--gpu) gpus=${2:?--gpus needs a list like 0, 0,1 or all}; shift 2 ;;
      --gpus=*|--gpu=*) gpus=${1#*=}; shift ;;
      --secret) s=${2:?--secret needs id=FILE}; shift 2
        id=${s%%=*} src=${s#*=}
        [[ $s == *=* && $id =~ ^[A-Za-z0-9_-]+$ && -n $src ]] || die "--secret takes id=FILE, got: $s"
        src=${src/#\~/$HOME}
        [[ -f $src ]] || die "--secret $id: no file $src"
        src=$(real "$src")
        if inside "$src" "$LAB_STATE_DIR" || inside "$src" "$DATA_DIR" || inside "$src" "$QUESTIONS_STATE" || inside "$src" "$STATS_LOG_DIR"; then
          die "--secret cannot expose data or lab state"
        fi
        secrets+=(-v "$src":"/run/secrets/$id:ro")
        [[ $id == github ]] && github=1 ;;
      *) break ;;   # the rest goes to the tool
    esac
  done
  local a   # lab options after the tool's own (lab.sh claude p --resume --gpus 0) would reach the tool
  for a in "$@"; do
    case $a in
      --ro|--own-only|--gpus|--gpu|--gpus=*|--gpu=*|--secret)
        die "put $a before the $tool options: lab.sh $tool $name [--ro] [--own-only] [--gpus LIST] [--secret id=FILE] [$tool args]" ;;
    esac
  done
  gpu_args "$gpus"
  check_resource
  podman image exists "$(image "$name" agent)" || die "no agent image for $name (run: lab.sh build $name)"
  project_access "$name"
  local stats_running=0
  if podman container exists "$STATS_CONTAINER"; then
    stats_running=1
    [[ $(podman container inspect -f '{{index .Config.Labels "airlock.stats.auth"}}/{{index .Config.Labels "airlock.stats.numeric"}}' "$STATS_CONTAINER") == project-v1/minimum-v1 ]] \
      || die "old stats container: run lab.sh setup and lab.sh stats restart before starting agents"
  else
    [[ $? == 1 ]] || die "could not check stats container"
  fi
  offer_agent_update "$tool" "$name" "$@"
  local networks="lab-$name-egress,$QUESTIONS_NET" stats=()
  [[ "lab-$name-egress" != "$STATS_NET" ]] || die "egress network collides with stats"
  if [[ $PROJECT_MODE == interactive ]]; then
    [[ $stats_running == 1 ]] || echo "lab: warning: $STATS_NAME is not running (lab.sh stats up)" >&2
    networks="$networks,$STATS_NET"
    AIRLOCK_STATS_TOKEN=$(<"$LAB_STATE_DIR/stats-tokens/$name"); export AIRLOCK_STATS_TOKEN
    stats=(--add-host "$STATS_NAME:$STATS_IP" -e AIRLOCK_STATS_TOKEN)
  else
    others=0
    unset AIRLOCK_STATS_TOKEN
  fi
  configure_project "$name"
  ensure_network "$QUESTIONS_NET" --internal --subnet "$QUESTIONS_NET_SUBNET"
  ensure_network "lab-$name-egress"
  local cname="lab-$name-$tool" n=2   # several at once: lab-p-claude, lab-p-claude-2, ...
  while podman container exists "$cname"; do cname="lab-$name-$tool-$n"; n=$((n + 1)); done
  [[ $mode == ro ]] && echo "lab: $cname sees Projects/$name read-only" >&2
  # Other projects (code, dummy data, exported aggregates) read-only under /projects; its own project on top
  local projects=()
  [[ $others == 1 ]] && projects=(-v "$PROJECTS_DIR":/projects:ro)
  [[ $others == 0 ]] && echo "lab: $cname sees no other project" >&2
  [[ -n $gpus ]] && echo "lab: $cname gets GPUs $gpus" >&2
  [[ ${#secrets[@]} -gt 0 ]] && echo "lab: $cname gets secrets in /run/secrets (readable by the agent)" >&2
  # Your git name and email (not the whole ~/.gitconfig), so the agent's commits are yours without it touching git config
  local git_id=() v
  if v=$(git config --global user.name 2>/dev/null) && [[ -n $v ]]; then
    git_id+=(-e "GIT_AUTHOR_NAME=$v" -e "GIT_COMMITTER_NAME=$v"); fi
  if v=$(git config --global user.email 2>/dev/null) && [[ -n $v ]]; then
    git_id+=(-e "GIT_AUTHOR_EMAIL=$v" -e "GIT_COMMITTER_EMAIL=$v"); fi
  # Read-only GitHub (--secret github=FILE): git settings in the environment, so they
  # hold only while the token is mounted. The credential helper answers for https://github.com only (an empty
  # value first drops any other helper); git@github.com: remotes are fetched over HTTPS with it. A push goes over
  # HTTPS too, where the read-only token is refused. gh reads the same file (its wrapper in agent.Containerfile).
  local github_git=()
  if [[ $github == 1 ]]; then
    local helper='!f() { test "$1" = get || return 0; t=$(cat /run/secrets/github 2>/dev/null) && test -n "$t" &&'
    helper+=' printf "username=x-access-token\npassword=%s\n" "$t"; }; f'
    local kv=("credential.https://github.com.helper=" "credential.https://github.com.helper=$helper"
              "url.https://github.com/.insteadOf=git@github.com:" "url.https://github.com/.insteadOf=ssh://git@github.com/")
    github_git=(-e "GIT_CONFIG_COUNT=${#kv[@]}"); local i
    for i in "${!kv[@]}"; do
      github_git+=(-e "GIT_CONFIG_KEY_$i=${kv[i]%%=*}" -e "GIT_CONFIG_VALUE_$i=${kv[i]#*=}")
    done
    echo "lab: $cname reads GitHub with the token in /run/secrets/github (fetch, clone, gh; no push)" >&2
  fi
  # airlock-questions: this project's token only (from the environment, never on the command line)
  local questions=(--add-host "$QUESTIONS_NAME:$QUESTIONS_IP")
  if [[ -f $QUESTIONS_TOKENS/$name ]]; then
    AIRLOCK_QUESTIONS_TOKEN=$(<"$QUESTIONS_TOKENS/$name"); export AIRLOCK_QUESTIONS_TOKEN
    questions+=(-e AIRLOCK_QUESTIONS_TOKEN)
  fi
  # Claude Code would otherwise load the account's claude.ai connectors (Drive, Gmail, Docs, ...): a way for data
  # to leave the lab, and into the user's mail, outside the airlocks. The variable must be in the process
  # environment (it has no effect in settings.json).
  podman run --rm -it --name "$cname" ${GPU_ARGS[@]+"${GPU_ARGS[@]}"} ${secrets[@]+"${secrets[@]}"} \
    ${git_id[@]+"${git_id[@]}"} ${github_git[@]+"${github_git[@]}"} ${questions[@]+"${questions[@]}"} \
    -e ENABLE_CLAUDEAI_MCP_SERVERS=false \
    --network "$networks" ${stats[@]+"${stats[@]}"} \
    --security-opt no-new-privileges \
    ${projects[@]+"${projects[@]}"} -v "$p":"/projects/$name:$mode" \
    -v "$RESOURCE_DIR":/resource:ro -v "$AGENT_HOME":/agent-home \
    -e HOME=/agent-home -w "/projects/$name" \
    "$(image "$name" agent)" "$tool" "$@"
}

cmd_run() {
  local name=${1:-} p; p=$(need_project "$name"); shift
  interactive_only "$name"
  local gpus="" raw=0 writes=() w
  while [[ $# -gt 0 ]]; do
    case $1 in
      --gpus|--gpu) gpus=${2:?--gpus needs a list like 0 or 0,1}; shift 2 ;;
      --gpus=*|--gpu=*) gpus=${1#*=}; shift ;;
      --write) : "${2:?--write needs a folder in Data, e.g. Transcriptome/Transcriptome1/processed}"
               writes+=("${2%/}"); shift 2 ;;
      --raw) raw=1; shift ;;
      --) shift; break ;;
      *) break ;;
    esac
  done
  [[ $# -gt 0 ]] || die "usage: lab.sh run <project> [--gpus 0,1] [--write DIR]... [--raw] -- <command...>"
  check_layout
  local out="$DATA_DIR/projects/$name"
  mkdir -p "$out"/{data,processed,summary,logs}
  local devices=() g
  for g in ${gpus//,/ }; do devices+=(--device "nvidia.com/gpu=$g"); done
  # The project's own folder is writable except its input data; --write adds other folders in Data
  # (e.g. a dataset's processed/ when preprocessing it). Never Data itself or meta/ (sample IDs, pseudo-ID maps).
  local mounts=(-v "$DATA_DIR":/data:ro -v "$out":"/data/projects/$name")
  for w in ${writes[@]+"${writes[@]}"}; do
    w=${w#/}; w=${w%/}
    [[ -d $DATA_DIR/$w ]] || die "--write: no folder $DATA_DIR/$w"
    inside "$DATA_DIR/$w" "$DATA_DIR" && [[ $(real "$DATA_DIR/$w") != "$(real "$DATA_DIR")" ]] \
      || die "--write: $w must be a folder inside DATA_DIR"
    inside "$DATA_DIR/$w" "$DATA_DIR/meta" && die "--write: meta/ holds the sample ID list and pseudo-ID maps"
    inside "$DATA_DIR/$w" "$out/data" && die "--write: $name's data/ stays read-only (inputs; link a dataset instead)"
    w=$(real "$DATA_DIR/$w"); mounts+=(-v "$w":"/data/${w#"$(real "$DATA_DIR")"/}")
  done
  # Last, so a --write on a parent folder (e.g. projects/<project>) cannot cover it with a writable mount
  mounts+=(-v "$out/data":"/data/projects/$name/data:ro")
  # airlock_core/ (pseudo-IDs, ID checks) is importable in the runner: from airlock_core.pseudo_ids import PseudoIdMap.
  # /opt/cohort-airlock/airlock_core is on PYTHONPATH too, so older scripts' "from pseudo_ids import ..." still work.
  local cmd=(podman run --rm --name "lab-$name-runner-$$" --network none --security-opt no-new-privileges
    "${mounts[@]}" -v "$RESOURCE_DIR":/resource:ro
    -v "$p":/code:ro -v "$REPO/airlock_core":/opt/cohort-airlock/airlock_core:ro
    -e PYTHONPATH=/opt/cohort-airlock:/opt/cohort-airlock/airlock_core -e SAMPLE_ID_FILE=/data/meta/sample_ids.txt
    -e PROJECT_DATA="/data/projects/$name" -w /code
    ${devices[@]+"${devices[@]}"} "$(image "$name" runner)" "$@")
  if [[ $raw == 1 ]]; then
    echo "lab: --raw: output is shown unchecked. Do not paste it to Claude." >&2
    exec "${cmd[@]}"
  fi
  local log; log="$out/logs/$(date +%Y%m%d-%H%M%S)-runner.log"
  echo "lab: running; output goes to $log (shown when done, if safe to paste)" >&2
  provenance "$name" "$p" "${writes[*]-}" "$gpus" "$@" >"$log"
  local status=0
  "${cmd[@]}" >>"$log" 2>&1 || status=$?
  echo "# finished: $(date -Iseconds 2>/dev/null || date), exit status $status" >>"$log"
  stats_env
  podman run --rm --network none --cap-drop all -v "$DATA_DIR/meta":/data/meta:ro -v "$log":/log.txt:ro \
    ${STATS_ENV[@]+"${STATS_ENV[@]}"} "$STATS_IMAGE" python runner_output.py /log.txt "$status" "$log"
  return "$status"
}

provenance() {  # header of each run log: what produced the outputs (code commit, image, command)
  local name=$1 p=$2 writes=$3 gpus=$4; shift 4
  local commit dirty=""
  commit=$(git -C "$p" rev-parse --short HEAD 2>/dev/null) || commit="(not a git repository)"
  [[ -n $(git -C "$p" status --porcelain 2>/dev/null | head -1) ]] && dirty=" + uncommitted changes"
  echo "# lab run: $(date -Iseconds 2>/dev/null || date)"
  echo "# project: $name; code: $commit$dirty"
  echo "# image: $(image "$name" runner) $(podman image inspect -f '{{.Id}}' "$(image "$name" runner)" 2>/dev/null | cut -c1-12)"
  echo "# writable: Data/projects/$name${writes:+ $writes}; gpus: ${gpus:-none}"
  echo "# command: $*"
}

cmd_export() {  # <project> [DIR...]: summary/ files that pass read_summary's checks -> Projects/<project>/results/
  local name=${1:-} p; p=$(need_project "$name"); shift || true
  interactive_only "$name"
  local src="$DATA_DIR/projects/$name/summary"
  [[ -d $src ]] || die "no $src (run: lab.sh new $name)"
  [[ -f $DATA_DIR/meta/sample_ids.txt ]] || die "no sample ID list at $DATA_DIR/meta/sample_ids.txt"
  [[ -L $p/results ]] && die "$p/results is a symlink; make it a folder"
  mkdir -p "$p/results"
  stats_env
  podman run --rm --network none --cap-drop all --security-opt no-new-privileges \
    -v "$src":/summary:ro -v "$DATA_DIR/meta":/data/meta:ro -v "$p/results":/out \
    ${STATS_ENV[@]+"${STATS_ENV[@]}"} "$STATS_IMAGE" python export.py /summary /out "$@"
  echo "lab: exported to $p/results/ (the project's Claude sees it; commit what should be kept)"
}

cmd_inventory() {  # list folders with IDs masked (default: Projects and Data); see inventory.py
  local ids="$DATA_DIR/meta/sample_ids.txt" mounts=() roots=() opts=() dirs=() i=0 d
  while [[ $# -gt 0 ]]; do
    case $1 in
      --skip) [[ $# -ge 2 ]] || die "--skip needs a folder name"; opts+=(--skip "$2"); shift 2 ;;
      --no-skip|--skip=*|--max-files=*|--peek-mb=*) opts+=("$1"); shift ;;
      -*) die "unknown option $1 (inventory takes --skip NAME, --no-skip, --max-files=N, --peek-mb=N)" ;;
      *) dirs+=("$1"); shift ;;
    esac
  done
  [[ ${#dirs[@]} -gt 0 ]] || dirs=("$PROJECTS_DIR" "$DATA_DIR")
  [[ -f $ids ]] || die "no sample ID list at $ids"
  for d in "${dirs[@]}"; do
    [[ -d $d ]] || die "no folder $d"
    d=$(real "$d"); mounts+=(-v "$d:/scan/$i:ro"); roots+=("/scan/$i=$d"); i=$((i + 1))
  done
  local out; out="$LAB_STATE_DIR/inventory/$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$out"
  stats_env
  podman run --rm --network none --cap-drop all --security-opt no-new-privileges \
    -v "$DATA_DIR/meta":/data/meta:ro -v "$out":/out "${mounts[@]}" ${STATS_ENV[@]+"${STATS_ENV[@]}"} \
    "$STATS_IMAGE" python inventory.py /out "${roots[@]}" ${opts[@]+"${opts[@]}"}
  echo "masked list (give this to Claude): $out/inventory.tsv"
  echo "full list (real paths; keep on this side): $out/inventory_full.tsv"
}

cmd_classify() {  # rules + a local LLM label the inventory; see airlock-stats/classify.py
  # The LLM must run on your own server: it reads file contents. It is called directly on that server's
  # internal network (LOCAL_LLM_NETWORK), with an OpenAI-compatible API (e.g. vLLM). The container has no
  # other network.
  local inv=${1:-}
  [[ -n $inv ]] || die "usage: lab.sh classify <inventory dir>"
  [[ -f $inv/inventory_full.tsv ]] || die "no $inv/inventory_full.tsv (run: lab.sh inventory)"
  local v
  for v in LOCAL_LLM_NETWORK LOCAL_LLM_URL LOCAL_LLM_MODEL LOCAL_LLM_CONTAINER; do
    [[ -n ${!v:-} ]] || die "set $v in $ENV_FILE (see config/site.env.example)"
  done
  local key=() ask=(--url "$LOCAL_LLM_URL" --model "$LOCAL_LLM_MODEL")
  if [[ -n ${LOCAL_LLM_KEY_FILE:-} ]]; then
    [[ -f $LOCAL_LLM_KEY_FILE ]] || die "no key file $LOCAL_LLM_KEY_FILE"
    key=(-v "$LOCAL_LLM_KEY_FILE":/run/llm.env:ro)
    ask+=(--key-file /run/llm.env --key-name "${LOCAL_LLM_KEY_NAME:-VLLM_API_KEY}")
  fi
  podman container exists "$LOCAL_LLM_CONTAINER" || die "$LOCAL_LLM_CONTAINER is not running (start the LLM server)"
  local ids="$DATA_DIR/meta/sample_ids.txt" mounts=() roots=() i=0 r
  [[ -f $ids ]] || die "no sample ID list at $ids"
  while IFS= read -r r; do
    [[ -d $r ]] || die "a folder in the inventory is not there any more: $r"
    mounts+=(-v "$r:/scan/$i:ro"); roots+=("/scan/$i=$r"); i=$((i + 1))
  done < <(tail -n +2 "$inv/inventory_full.tsv" | cut -f2 | sort -u)
  stats_env
  local run=(podman run --rm --network "$LOCAL_LLM_NETWORK" --cap-drop all --security-opt no-new-privileges
    ${key[@]+"${key[@]}"} ${STATS_ENV[@]+"${STATS_ENV[@]}"})

  # The server must not log request text: real data would then show up in its logs (and in the
  # terminal when someone looks at them). Send a harmless request first and look for it in the log.
  local canary; canary="canary-$(od -An -N8 -tx1 /dev/urandom | tr -d ' \n')"
  "${run[@]}" "$STATS_IMAGE" python classify.py --canary "$canary" "${ask[@]}" \
    || die "could not reach $LOCAL_LLM_URL on $LOCAL_LLM_NETWORK"
  if podman logs "$LOCAL_LLM_CONTAINER" 2>&1 | grep -q "$canary"; then
    die "$LOCAL_LLM_CONTAINER logs request text; no real data sent. Turn request logging off in the LLM server first."
  fi

  "${run[@]}" -v "$(real "$inv")":/inv -v "$DATA_DIR/meta":/data/meta:ro \
    "${mounts[@]}" "$STATS_IMAGE" python classify.py /inv "${roots[@]}" "${ask[@]}" --workers "${LOCAL_LLM_WORKERS:-4}"
  echo "labels added to $inv/inventory.tsv (give this to the agent) and inventory_full.tsv (with the model's reasons)"
}

# RStudio Server, for people (no coding agents in these images). Each one listens on a localhost port with the
# password in $LAB_STATE_DIR/rstudio.env (user root: rocker's rootless mode, so files belong to you on the host).
RSTUDIO_IMAGE=localhost/lab-rstudio

rstudio_env() {  # env file with PASSWORD=..., made on first use; --env-file keeps it off the command line
  local f="$LAB_STATE_DIR/rstudio.env"
  if [[ ! -f $f ]]; then
    mkdir -p "$LAB_STATE_DIR"
    (umask 077; printf 'PASSWORD=%s\n' "$(head -c 18 /dev/urandom | base64 | tr -d '/+=')" > "$f")
  fi
  echo "$f"
}

port_free() { ! (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

gpu_args() {  # "", "all" or "0,1" -> --device options in the array GPU_ARGS
  GPU_ARGS=(); local g
  for g in ${1//,/ }; do GPU_ARGS+=(--device "nvidia.com/gpu=$g"); done
}

git_args() {  # your ssh keys and git identity, read-only, for git push from RStudio
  GIT_ARGS=()
  [[ -d $HOME/.ssh ]] && GIT_ARGS+=(-v "$HOME/.ssh":/root/.ssh:ro)
  [[ -f $HOME/.gitconfig ]] && GIT_ARGS+=(-v "$HOME/.gitconfig":/root/.gitconfig:ro)
  return 0
}

rstudio_started() {  # <container> <port>
  echo "lab: $1 on localhost:$2, user root, password: $(sed -n 's/^PASSWORD=//p' "$(rstudio_env)")"
  echo "     from your computer: ssh -L $2:localhost:$2 $(hostname -s), then open http://localhost:$2"
}

cmd_rstudio() {
  case ${1:-} in
    build) podman build -t "$RSTUDIO_IMAGE" -f "$HERE/rstudio.Containerfile" "$HERE" ;;
    up) rstudio_general ;;
    down) podman stop lab-rstudio ;;
    "") die "usage: lab.sh rstudio build|up|down, or: lab.sh rstudio <project> [--data] [--gpus 0,1] | down" ;;
    *) rstudio_project "$@" ;;
  esac
}

rstudio_general() {  # the whole server: Projects, Data, Resource read-write
  check_layout
  podman image exists "$RSTUDIO_IMAGE" || die "no RStudio image (run: lab.sh rstudio build)"
  local dir=${RSTUDIO_DIR:-$LAB_STATE_DIR/rstudio} port=${RSTUDIO_PORT:-8012} x d found=()
  if podman container exists lab-rstudio; then rstudio_started lab-rstudio "$port"; return; fi
  # agent logins in the RStudio home would put an agent next to all the data
  for d in .claude .codex .gemini; do
    [[ -n $(ls -A "$dir/home/$d" 2>/dev/null) ]] && found+=("$dir/home/$d")
  done
  [[ ${#found[@]} -eq 0 ]] || die "coding agent settings in the RStudio home: ${found[*]}
     agents must not run next to the data; move these out (agents run with lab.sh claude|codex|agy <project>)"
  port_free "$port" || die "port $port is in use (the old rstudio container? podman stop rstudio), or set RSTUDIO_PORT"
  mkdir -p "$dir/home"
  local args=(-v "$dir/home":/root -v "$PROJECTS_DIR":/root/Projects -v "$DATA_DIR":/root/Data
              -v "$RESOURCE_DIR":/root/Resource -p "127.0.0.1:$port:8787")
  [[ -f $dir/etc/Rprofile.site ]] && args+=(-v "$dir/etc/Rprofile.site":/usr/local/lib/R/etc/Rprofile.site)
  [[ -f $dir/etc/rsession.conf ]] && args+=(-v "$dir/etc/rsession.conf":/etc/rstudio/rsession.conf)
  [[ -d $dir/site-library ]] && args+=(-v "$dir/site-library":/usr/local/lib/R/host-site-library)
  [[ -d $HOME/.config/rclone ]] && args+=(-v "$HOME/.config/rclone":/root/.config/rclone:ro)
  for x in ${RSTUDIO_EXTRA_PORTS:-}; do args+=(-p "127.0.0.1:$x"); done
  for x in ${RSTUDIO_EXTRA_MOUNTS:-}; do   # HOST:CONTAINER[:ro], e.g. old folders during a migration
    [[ $x == /*:/* ]] || die "RSTUDIO_EXTRA_MOUNTS: $x is not HOST:CONTAINER[:ro] with absolute paths"
    [[ -e ${x%%:*} ]] || die "RSTUDIO_EXTRA_MOUNTS: no ${x%%:*}"
    inside "${x%%:*}" "$LAB_STATE_DIR/agent-homes" || inside "${x%%:*}" "$LAB_STATE_DIR/home" || [[ ${x%%:*}/ =~ /\.(claude|codex|gemini)/ ]] \
      && die "RSTUDIO_EXTRA_MOUNTS: ${x%%:*} holds coding agent settings"
    args+=(-v "$x")
  done
  gpu_args "${RSTUDIO_GPUS-all}"; git_args
  podman run -d --rm --name lab-rstudio --pids-limit 65536 --env-file "$(rstudio_env)" \
    "${args[@]}" ${GPU_ARGS[@]+"${GPU_ARGS[@]}"} ${GIT_ARGS[@]+"${GIT_ARGS[@]}"} "$RSTUDIO_IMAGE" >/dev/null
  rstudio_started lab-rstudio "$port"
}

rstudio_project() {  # <project> [--data] [--gpus LIST] | <project> down
  local name=$1 p; p=$(need_project "$name"); shift
  local cname="lab-$name-rstudio" data=0 gpus=""
  if [[ ${1:-} == down ]]; then podman stop "$cname"; return; fi
  while [[ $# -gt 0 ]]; do
    case $1 in
      --data) data=1; shift ;;
      --gpus|--gpu) gpus=${2:?--gpus needs a list like 0 or 0,1}; shift 2 ;;
      --gpus=*|--gpu=*) gpus=${1#*=}; shift ;;
      *) die "rstudio: unknown option $1" ;;
    esac
  done
  check_layout
  if [[ $data == 1 ]]; then interactive_only "$name"; fi
  podman container exists "$cname" && die "$cname is already running (stop it: lab.sh rstudio $name down)"
  local base img id; base=$(image "$name" runner) img=$(image "$name" rstudio)
  podman image exists "$base" || die "no runner image for $name (run: lab.sh build $name)"
  id=$(podman image inspect -f '{{.Id}}' "$base")
  if [[ $(podman image inspect -f '{{index .Labels "lab.base"}}' "$img" 2>/dev/null) != "$id" ]]; then
    echo "lab: building $img (RStudio on the current runner image)" >&2
    podman build -t "$img" --label "lab.base=$id" --build-arg "BASE=$base" \
      -f "$HERE/rstudio-project.Containerfile" "$HERE" >&2
  fi
  local port=${RSTUDIO_PROJECT_PORT:-8020}
  while ! port_free "$port"; do port=$((port + 1)); done
  local st="$LAB_STATE_DIR/rstudio-projects/$name"   # RStudio's settings and open files for this project
  mkdir -p "$st/home"
  printf 'session-default-working-dir=/projects/%s\nsession-default-new-project-dir=/projects/%s\n' \
    "$name" "$name" > "$st/rsession.conf"
  local args=(-v "$p":"/projects/$name" -v "$RESOURCE_DIR":/resource:ro -v "$st/home":/root
              -v "$st/rsession.conf":/etc/rstudio/rsession.conf:ro -p "127.0.0.1:$port:8787")
  if [[ $data == 1 ]]; then   # the same data mounts as lab.sh run
    local out="$DATA_DIR/projects/$name"
    mkdir -p "$out"/{data,processed,summary,logs}
    args+=(-v "$DATA_DIR":/data:ro -v "$out":"/data/projects/$name" -v "$out/data":"/data/projects/$name/data:ro"
           -e "PROJECT_DATA=/data/projects/$name")
  fi
  gpu_args "$gpus"; git_args
  podman run -d --rm --name "$cname" --pids-limit 65536 --env-file "$(rstudio_env)" \
    "${args[@]}" ${GPU_ARGS[@]+"${GPU_ARGS[@]}"} ${GIT_ARGS[@]+"${GIT_ARGS[@]}"} "$img" >/dev/null
  rstudio_started "$cname" "$port"
  if [[ $data == 1 ]]; then
    echo "     real data at /data (Data/projects/$name writable). Interactive work leaves no provenance log:" \
         "rerun final results with lab.sh run." >&2
  else
    echo "     dummy data only (PROJECT_DATA not set, scripts use sample/); add --data for the real data" >&2
  fi
}

cmd_status() {
  podman ps -a --filter "name=$STATS_NAME" --filter "name=$QUESTIONS_NAME" --filter name=lab- \
    --format '{{.Names}}\t{{.Status}}\t{{.Image}}'
  podman network ls --filter "name=$QUESTIONS_NET" --filter "name=$STATS_NET" --filter name=lab- --format '{{.Name}}'
}

case ${1:-} in
  setup) cmd_setup ;;
  stats) shift; cmd_stats "$@" ;;
  questions) shift; cmd_questions "$@" ;;
  mode) shift; cmd_mode "$@" ;;
  new) shift; cmd_new "$@" ;;
  link) shift; cmd_link "$@" ;;
  build) shift; cmd_build "$@" ;;
  update) shift; cmd_update "$@" ;;
  claude|codex|agy) tool=$1; shift; cmd_agent "$tool" "$@" ;;
  run) shift; cmd_run "$@" ;;
  export) shift; cmd_export "$@" ;;
  rstudio) shift; cmd_rstudio "$@" ;;
  resources) cmd_resources ;;
  inventory) shift; cmd_inventory "$@" ;;
  classify) shift; cmd_classify "$@" ;;
  status) cmd_status ;;
  *) awk 'NR > 1 && !/^#/ { exit } NR > 1 { sub(/^# ?/, ""); print }' "$0"; exit 1 ;;
esac
