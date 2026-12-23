#!/usr/bin/env bash
# Run the example PrairieLearn course (integrations/prairielearn/example-course)
# in the official PrairieLearn image, in local development mode, for
# e2e/prairielearn/prairielearn.spec.ts.
#
#   e2e/prairielearn/prairielearn.sh start   # copy the course, write its
#                                            # config.json, start, wait
#   e2e/prairielearn/prairielearn.sh stop    # remove the container and copy
#
# The course is copied to a temporary directory (the container may write to
# it) and given serverFilesCourse/purplex/config.json with the development
# key that `python manage.py seed_e2e_embeds` creates. PrairieLearn serves on
# http://localhost:3000; the browser loads the embed from PURPLEX_ORIGIN.
# PrairieLearn never connects to Purplex.
#
# Environment (all optional):
#   PL_IMAGE        image to run (pinned by digest below)
#   PL_CONTAINER    container name (purplex-pl-e2e)
#   PL_PORT         host port (3000; the seeded integration allows only 3000)
#   PL_COURSE_DIR   where to put the course copy (a new temporary directory)
#   PURPLEX_ORIGIN  Purplex address the browser uses (http://localhost:5173)
set -euo pipefail

# prairielearn/prairielearn:latest as pulled on 2026-12-19. Update the
# digest deliberately: PrairieLearn changes its pages and course schema.
PL_IMAGE="${PL_IMAGE:-prairielearn/prairielearn@sha256:cc44dfe475e9bf9d383d47ee0897711c4d1d41006de2354fbef11fc14fc09774}"
PL_CONTAINER="${PL_CONTAINER:-purplex-pl-e2e}"
PL_PORT="${PL_PORT:-3000}"
PURPLEX_ORIGIN="${PURPLEX_ORIGIN:-http://localhost:5173}"
# Development-only key, the one seed_e2e_embeds creates (E2E_PL_DOCKER_*).
KEY_ID="e2e-pl-docker-key"
SECRET="e2e-only-prairielearn-docker-secret-not-for-production" # pragma: allowlist secret

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
COURSE_SRC="$ROOT/integrations/prairielearn/example-course"
STATE_FILE="${TMPDIR:-/tmp}/$PL_CONTAINER.course-dir"

start() {
  if docker ps -a --format '{{.Names}}' | grep -qx "$PL_CONTAINER"; then
    echo "Container $PL_CONTAINER exists; run '$0 stop' first." >&2
    exit 1
  fi
  local dir="${PL_COURSE_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/purplex-pl-course.XXXXXX")}"
  mkdir -p "$dir"
  cp -R "$COURSE_SRC/." "$dir/"
  rm -f "$dir/serverFilesCourse/purplex/config.json"
  cat > "$dir/serverFilesCourse/purplex/config.json" <<EOF
{"origin": "$PURPLEX_ORIGIN", "kid": "$KEY_ID", "keys": {"$KEY_ID": "$SECRET"}}
EOF
  # The container's user must be able to read the copy.
  chmod -R a+rX "$dir"
  echo "$dir" > "$STATE_FILE"

  docker run -d --name "$PL_CONTAINER" -p "$PL_PORT:3000" -v "$dir:/course" "$PL_IMAGE" > /dev/null
  echo "Started $PL_CONTAINER from $PL_IMAGE with the course in $dir"

  for _ in $(seq 1 180); do
    if docker logs "$PL_CONTAINER" 2>&1 | grep -q "PrairieLearn server ready"; then
      echo "PrairieLearn is ready on http://localhost:$PL_PORT"
      return 0
    fi
    if [ "$(docker inspect -f '{{.State.Running}}' "$PL_CONTAINER")" != "true" ]; then
      break
    fi
    sleep 2
  done
  echo "PrairieLearn did not start:" >&2
  docker logs "$PL_CONTAINER" 2>&1 | tail -50 >&2
  exit 1
}

stop() {
  docker rm -f "$PL_CONTAINER" > /dev/null 2>&1 || true
  if [ -f "$STATE_FILE" ]; then
    local dir
    dir="$(cat "$STATE_FILE")"
    # Files the container created belong to its user: remove them from inside.
    docker run --rm -v "$dir:/course" --entrypoint sh "$PL_IMAGE" -c 'rm -rf /course/* /course/.[!.]*' > /dev/null 2>&1 || true
    rm -rf "$dir"
    rm -f "$STATE_FILE"
  fi
  echo "Stopped $PL_CONTAINER"
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  *)
    echo "usage: $0 start|stop" >&2
    exit 2
    ;;
esac
