#!/usr/bin/env bash
# Prints "needed=true" or "needed=false" for the scan jobs in security.yml.
#
# Pull requests skip the expensive scans only when git confirms that none of
# the paths below changed. Everything else (another event, a failed diff, a
# missing base commit) prints true, so a mistake here runs a scan too many
# and never one too few.
#
# On pull_request events the checkout is GitHub's merge commit, whose first
# parent is the base branch: HEAD^1..HEAD is the pull request's diff. The
# checkout needs fetch-depth: 2.
set -uo pipefail

paths=(
  'requirements.txt'
  ':(glob)purplex/**/*.py'
  'purplex/client/package.json'
  'purplex/client/yarn.lock'
  ':(glob)Dockerfile*'
  '.github/workflows/security.yml'
  '.github/scripts/security-scan-needed.sh'
)

if [ "${GITHUB_EVENT_NAME:-}" = "pull_request" ] &&
  git diff --quiet --no-renames HEAD^1 HEAD -- "${paths[@]}"; then
  echo "needed=false"
else
  echo "needed=true"
fi
