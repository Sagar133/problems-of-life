#!/usr/bin/env bash
# Fails while any reviewer's standing verdict on a pull request is "changes requested".
#
# Reads the pull request's reviews (the REST list, `GET /repos/{repo}/pulls/{n}/reviews`, every page
# concatenated) on stdin. A reviewer's standing verdict is their latest APPROVED, CHANGES_REQUESTED or
# DISMISSED review: a later COMMENTED review does not lift a request for changes, as on GitHub itself.
# Bots count the same as people, since CodeRabbit and Codex request changes too.
#
#   gh api repos/OWNER/REPO/pulls/N/reviews --paginate | .github/scripts/review-gate.sh
set -euo pipefail

blocking=$(jq -rs '
  add // []
  | map(select(.state == "APPROVED" or .state == "CHANGES_REQUESTED" or .state == "DISMISSED"))
  | group_by(.user.login)
  | map(max_by(.submitted_at))
  | map(select(.state == "CHANGES_REQUESTED") | .user.login)
  | .[]')

if [ -n "$blocking" ]; then
  echo "Changes are still requested by:"
  printf '  %s\n' $blocking
  echo "Fix what they asked and have them re-review (or dismiss a stale review with a reason)."
  exit 1
fi
echo "No reviewer is requesting changes."
