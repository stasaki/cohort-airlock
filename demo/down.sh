#!/usr/bin/env bash
# Stop the cohort-airlock demo: its containers and networks.
#
#   demo/down.sh [--dir DIR] [--images] [--purge]
#
# --images  also remove the demo's images (rebuilt by the next demo/up.sh)
# --purge   also remove DIR (default ~/cohort-airlock-demo): data, project, answer key, agent logins
# Only containers, networks and images with the demo's names are touched.
set -euo pipefail

DEMO=${DEMO_DIR:-$HOME/cohort-airlock-demo}
IMAGES=0 PURGE=0
die() { echo "demo: $*" >&2; exit 1; }
while [[ $# -gt 0 ]]; do
  case $1 in
    --dir) DEMO=${2:?--dir needs a folder}; shift 2 ;;
    --images) IMAGES=1; shift ;;
    --purge) PURGE=1; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) die "unknown option $1 (see --help)" ;;
  esac
done
[[ ! -e $DEMO || -f $DEMO/.cohort-airlock-demo ]] || die "$DEMO is not a demo folder"

podman ps -a --format '{{.Names}}' | grep -E '^(demo-airlock-(stats|questions)|lab-airlock-demo-.+)$' \
  | while IFS= read -r c; do podman rm -f "$c" >/dev/null && echo "removed container $c"; done || true
for n in demo-airlock-net demo-airlock-questions-net lab-airlock-demo-egress; do
  podman network exists "$n" && podman network rm "$n" >/dev/null && echo "removed network $n"
done
if [[ $IMAGES == 1 ]]; then
  for i in localhost/airlock-demo-stats localhost/airlock-demo-questions localhost/lab-airlock-demo-runner \
           localhost/lab-airlock-demo-agent; do
    podman image exists "$i" && podman rmi "$i" >/dev/null && echo "removed image $i"
  done
fi
if [[ $PURGE == 1 && -d $DEMO ]]; then
  rm -rf -- "$DEMO" && echo "removed $DEMO"
fi
exit 0
