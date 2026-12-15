#!/bin/sh
# gh in the agent image (installed as /usr/local/bin/gh by agent.Containerfile). With the read-only GitHub token
# that lab.sh mounts for --secret github=FILE, gh gets it as GH_TOKEN; the agent's own shell never holds it.
# Without the token, gh runs as is (not logged in).
if [ -z "${GH_TOKEN:-}" ] && [ -r /run/secrets/github ]; then
  GH_TOKEN=$(cat /run/secrets/github) && export GH_TOKEN
fi
exec /opt/gh/bin/gh "$@"
