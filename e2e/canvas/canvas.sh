#!/usr/bin/env bash
# Run open-source Canvas LMS locally, at one pinned release, to test the LTI
# embed against a real platform. Local only: a first build takes about
# 15 minutes and 12 GB, so CI uses the mock platform instead.
#
#   e2e/canvas/canvas.sh build    # clone, configure, build images and assets,
#                                 # create the database (safe to run again)
#   e2e/canvas/canvas.sh start    # start Canvas and wait until it answers
#   e2e/canvas/canvas.sh status   # what is running, and does it answer
#   e2e/canvas/canvas.sh stop     # stop the containers, keep all data
#   e2e/canvas/canvas.sh reset    # delete the database and state, keep images,
#                                 # gems, node modules and compiled assets
#   e2e/canvas/canvas.sh token    # mint an admin API token into the state file
#   e2e/canvas/canvas.sh provision  # register Purplex, make a course with
#                                 # assignments (Purplex must be running)
#   e2e/canvas/canvas.sh runner FILE.rb  # run a Ruby file inside Canvas
#
# Canvas is cloned outside this repository, from the official repository only.
# Generated passwords and tokens go to the state directory next to the clone
# (mode 700, files 600) and are never printed: every checkout of this repository
# uses the same Canvas, so none of them holds its state.
#
# Canvas serves on http://127.0.0.1:8900. Open Purplex on http://localhost:5173:
# the browser then treats the two as different sites, as in production.
#
# Environment (all optional):
#   CANVAS_HOME       where the clone lives (~/.cache/purplex-canvas)
#   CANVAS_STATE_DIR  where the state files are ($CANVAS_HOME/state)
#   PURPLEX_URL       provision only: Purplex as browsers open it
#                     (http://localhost:5173)
set -euo pipefail

CANVAS_REPO="https://github.com/instructure/canvas-lms"
# Newest release tag on 2026-12-28. Change both lines together, then run
# reset and build: Canvas migrates its database forward only.
CANVAS_TAG="release/2026-05-20.143"
CANVAS_SHA="2e2b4a46d08e32667d4845f7b78e1214250345d3" # pragma: allowlist secret

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CANVAS_HOME="${CANVAS_HOME:-$HOME/.cache/purplex-canvas}"
CANVAS_DIR="$CANVAS_HOME/canvas-lms"
CANVAS_DOMAIN="127.0.0.1:8900" # also the published port in docker-compose.purplex.yml
CANVAS_URL="http://$CANVAS_DOMAIN"
PROJECT="purplex-canvas"
STATE_DIR="${CANVAS_STATE_DIR:-$CANVAS_HOME/state}"
STATE_FILE="$STATE_DIR/canvas.env"
ADMIN_EMAIL="admin@canvas.invalid"

say() { echo "[canvas] $*"; }
die() { echo "[canvas] $*" >&2; exit 1; }

compose() {
  docker compose -p "$PROJECT" --project-directory "$CANVAS_DIR" \
    -f "$CANVAS_DIR/docker-compose.yml" \
    -f "$CANVAS_DIR/docker-compose.override.yml" \
    -f "$HERE/docker-compose.purplex.yml" "$@"
}

in_canvas() { compose run --rm -T "$@"; }

psql_canvas() {
  compose exec -T postgres psql -U postgres -d canvas_development -v ON_ERROR_STOP=1 -Atqc "$1"
}

# --- state file: KEY=value lines, read back without executing them ----------

state_get() {
  [ -f "$STATE_FILE" ] || return 0
  sed -n "s/^$1=//p" "$STATE_FILE" | tail -1
}

state_set() {
  mkdir -p "$STATE_DIR"
  chmod 700 "$STATE_DIR"
  local tmp
  tmp="$(umask 077; mktemp "$STATE_DIR/.canvas.env.XXXXXX")"
  if [ -f "$STATE_FILE" ]; then grep -v "^$1=" "$STATE_FILE" > "$tmp" || true; fi
  printf '%s=%s\n' "$1" "$2" >> "$tmp"
  mv "$tmp" "$STATE_FILE"
}

random_secret() { od -An -N24 -tx1 /dev/urandom | tr -d ' \n'; }

# --- steps ------------------------------------------------------------------

fetch_source() {
  if [ ! -d "$CANVAS_DIR/.git" ]; then
    say "cloning $CANVAS_REPO at $CANVAS_TAG into $CANVAS_DIR"
    mkdir -p "$CANVAS_HOME"
    git -c advice.detachedHead=false clone --quiet --depth 1 \
      --branch "$CANVAS_TAG" "$CANVAS_REPO" "$CANVAS_DIR"
  fi
  check_source
}

check_source() {
  [ -d "$CANVAS_DIR/.git" ] || die "no Canvas clone in $CANVAS_DIR; run '$0 build' first"
  local head
  head="$(git -C "$CANVAS_DIR" rev-parse HEAD)"
  [ "$head" = "$CANVAS_SHA" ] ||
    die "$CANVAS_DIR is at $head, expected $CANVAS_SHA ($CANVAS_TAG). Move it away and build again."
}

# Everything written here is gitignored by Canvas.
configure() {
  cp "$CANVAS_DIR"/docker-compose/config/*.yml "$CANVAS_DIR/config/"
  # Without its "version" key, which only makes every command print a warning.
  sed '/^version:/d' "$CANVAS_DIR/config/docker-compose.override.yml.example" > "$CANVAS_DIR/docker-compose.override.yml"
  # Canvas's example override names this file for a service we do not start.
  printf 'COMPOSE_FILE=docker-compose.yml:docker-compose.override.yml\n' > "$CANVAS_DIR/.env"

  cat > "$CANVAS_DIR/config/domain.yml" <<YML
development:
  domain: "$CANVAS_DOMAIN"
YML
  # No mail server: keep messages inside Canvas instead of failing jobs.
  cat > "$CANVAS_DIR/config/outgoing_mail.yml" <<YML
development:
  delivery_method: "test"
  domain: "canvas.invalid"
  outgoing_address: "canvas@canvas.invalid"
  default_name: "Local Canvas"
YML
  # Canvas's example signs id_tokens with a published 512-bit key, which
  # current JWT libraries warn about or refuse. Drop it; setup_database has
  # Canvas generate its own 2048-bit keys, as a hosted Canvas would have.
  awk '
    /^      lti-keys:/ { skip = 1; next }
    skip && match($0, /[^ ]/) && RSTART <= 7 { skip = 0 }
    !skip
  ' "$CANVAS_DIR/docker-compose/config/dynamic_settings.yml" > "$CANVAS_DIR/config/dynamic_settings.yml"
}

build_images() {
  say "building images"
  # USER_ID: the containers write to the mounted clone as this user.
  compose build --pull --build-arg USER_ID="$(id -u)" postgres web jobs
}

build_assets() {
  say "installing gems and node packages, compiling assets"
  in_canvas web ./script/install_assets.sh
}

wait_for_postgres() {
  for _ in $(seq 1 60); do
    if psql_canvas "select 1" > /dev/null 2>&1; then return 0; fi
    sleep 2
  done
  compose logs --tail 50 postgres >&2
  die "PostgreSQL did not start"
}

database_ready() {
  [ "$(psql_canvas "select to_regclass('public.pseudonyms') is not null" 2> /dev/null)" = "t" ] &&
    [ -n "$(psql_canvas "select 1 from pseudonyms where unique_id = '$ADMIN_EMAIL' limit 1")" ]
}

setup_database() {
  compose up -d postgres redis
  wait_for_postgres
  if database_ready; then
    [ -n "$(state_get CANVAS_ADMIN_PASSWORD)" ] ||
      die "Canvas has a database but $STATE_FILE has no admin password; run '$0 reset', then build"
    say "database exists; running migrations"
    in_canvas web bundle exec rake db:migrate
  else
    say "creating the database"
    [ -n "$(state_get CANVAS_ADMIN_PASSWORD)" ] || state_set CANVAS_ADMIN_PASSWORD "$(random_secret)"
    state_set CANVAS_ADMIN_EMAIL "$ADMIN_EMAIL"
    # -e NAME without a value passes it from this process, so the password is
    # not visible in the process list.
    CANVAS_LMS_ADMIN_EMAIL="$ADMIN_EMAIL" \
    CANVAS_LMS_ADMIN_PASSWORD="$(state_get CANVAS_ADMIN_PASSWORD)" \
    CANVAS_LMS_ACCOUNT_NAME="Purplex local Canvas" \
    CANVAS_LMS_STATS_COLLECTION="opt_out" \
      in_canvas -e CANVAS_LMS_ADMIN_EMAIL -e CANVAS_LMS_ADMIN_PASSWORD \
      -e CANVAS_LMS_ACCOUNT_NAME -e CANVAS_LMS_STATS_COLLECTION \
      web bundle exec rake db:create db:initial_setup
  fi
  # Does nothing when keys exist and are recent.
  in_canvas -e DISABLE_SPRING=1 web bundle exec rails runner 'Lti::KeyStorage.rotate_keys'
}

answers() {
  [ "$(curl -s -o /dev/null -m 30 -w '%{http_code}' "$CANVAS_URL/health_check")" = "200" ]
}

build() {
  fetch_source
  configure
  build_images
  build_assets
  setup_database
  say "built. Next: $0 start"
}

start() {
  check_source
  configure
  compose up -d postgres redis
  wait_for_postgres
  database_ready || die "no Canvas database; run '$0 build' first"
  compose up -d web jobs
  state_set CANVAS_URL "$CANVAS_URL"
  say "waiting for $CANVAS_URL (the first request boots Rails)"
  for _ in $(seq 1 60); do
    if answers; then
      say "Canvas answers on $CANVAS_URL"
      return 0
    fi
    sleep 5
  done
  compose logs --tail 80 web >&2
  die "Canvas did not answer on $CANVAS_URL"
}

status() {
  check_source
  say "source: $CANVAS_TAG ($CANVAS_SHA) in $CANVAS_DIR"
  say "state file: $STATE_FILE$([ -f "$STATE_FILE" ] || echo ' (missing)')"
  compose ps --all --format 'table {{.Service}}\t{{.Status}}\t{{.Ports}}'
  if answers; then say "$CANVAS_URL answers"; else say "$CANVAS_URL does not answer"; return 1; fi
}

stop() {
  check_source
  compose stop
}

# Volumes that only hold installed or compiled files are kept, because they
# are what takes the time to build. Everything about users and courses goes.
reset() {
  check_source
  compose rm --stop --force --volumes # anonymous volumes only, such as Redis's
  compose down
  if docker volume inspect "${PROJECT}_pg_data" > /dev/null 2>&1; then
    docker volume rm "${PROJECT}_pg_data" > /dev/null
  fi
  rm -f "$STATE_FILE" "$STATE_DIR/provision.json"
  say "database and state deleted. Next: $0 build"
}

run_ruby() {
  local file="${1:-}"
  [ -f "$file" ] || die "usage: $0 runner FILE.rb"
  # The code goes over stdin, so nothing of it shows in the process list.
  compose exec -T -e DISABLE_SPRING=1 jobs bundle exec rails runner - < "$file"
}

mint_token() {
  local out token
  out="$(run_ruby "$HERE/admin_token.rb")"
  token="$(printf '%s\n' "$out" | sed -n 's/^PURPLEX_TOKEN=//p' | tail -1)"
  [ -n "$token" ] || die "Canvas did not return a token"
  state_set CANVAS_ADMIN_TOKEN "$token"
  say "admin API token written to $STATE_FILE as CANVAS_ADMIN_TOKEN"
}

provision() {
  check_source
  answers || die "$CANVAS_URL does not answer; run '$0 start' first"
  CANVAS_STATE_DIR="$STATE_DIR" python3 "$HERE/provision.py"
}

case "${1:-}" in
  build) build ;;
  start) start ;;
  status) status ;;
  stop) stop ;;
  reset) reset ;;
  token) mint_token ;;
  provision) provision ;;
  runner) shift; run_ruby "$@" ;;
  *)
    echo "usage: $0 build|start|status|stop|reset|token|provision|runner FILE.rb" >&2
    exit 2
    ;;
esac
