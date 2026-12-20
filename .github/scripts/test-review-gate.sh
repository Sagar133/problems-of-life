#!/usr/bin/env bash
# Tests for review-gate.sh: feeds it review lists and checks whether it passes or fails.
set -euo pipefail
gate="$(dirname "$0")/review-gate.sh"
fails=0

expect() {
  local want=$1 name=$2 json=$3 got=pass
  printf '%s' "$json" | "$gate" >/dev/null || got=fail
  if [ "$got" = "$want" ]; then echo "ok   $name"; else echo "FAIL $name: wanted $want, got $got"; fails=$((fails + 1)); fi
}

r() { printf '{"user":{"login":"%s"},"state":"%s","submitted_at":"%s"}' "$1" "$2" "$3"; }

expect pass "no reviews" '[]'
expect pass "only comments" "[$(r a COMMENTED 2026-12-01T00:00:00Z)]"
expect fail "changes requested" "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z)]"
expect fail "a later comment does not lift a request" \
  "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z),$(r a COMMENTED 2026-12-02T00:00:00Z)]"
expect pass "a later approval lifts a request" \
  "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z),$(r a APPROVED 2026-12-02T00:00:00Z)]"
expect pass "a dismissed request no longer blocks" \
  "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z),$(r a DISMISSED 2026-12-02T00:00:00Z)]"
expect fail "one reviewer's approval does not lift another's request" \
  "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z),$(r b APPROVED 2026-12-02T00:00:00Z)]"
expect fail "a request after an approval blocks" \
  "[$(r a APPROVED 2026-12-01T00:00:00Z),$(r a CHANGES_REQUESTED 2026-12-02T00:00:00Z)]"
expect fail "pages are read together" \
  "[$(r a CHANGES_REQUESTED 2026-12-01T00:00:00Z)][$(r b COMMENTED 2026-12-02T00:00:00Z)]"

[ "$fails" -eq 0 ] || { echo "$fails failed"; exit 1; }
