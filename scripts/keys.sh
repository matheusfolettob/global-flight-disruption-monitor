#!/usr/bin/env bash
# API keys live in the macOS Keychain (service "gfdm"), never in the project folder, so no
# file in the folder (and no AI session that reads the folder) can expose them.
#
#   scripts/keys.sh            which keys are stored (never prints a value)
#   scripts/keys.sh import     moves the keys still written in .env to the Keychain and
#                              deletes those lines from .env (one time)
#   scripts/keys.sh set NAME   asks for one key (typing is hidden) and stores it
#
# scripts/start.sh reads them from the Keychain each time it starts the containers.
set -euo pipefail
cd "$(dirname "$0")/.."

SERVICE="gfdm"
NAMES=(OPENSKY_CLIENT_ID OPENSKY_CLIENT_SECRET WINGBITS_API_KEY FR24_API_TOKEN AEROAPI_KEY)

if ! command -v security >/dev/null 2>&1; then
  echo "The macOS 'security' command is not available here."; exit 1
fi
get() { security find-generic-password -s "$SERVICE" -a "$1" -w 2>/dev/null || true; }
put() { security add-generic-password -U -s "$SERVICE" -a "$1" -w "$2" >/dev/null; }
known() { local n; for n in "${NAMES[@]}"; do [ "$n" = "$1" ] && return 0; done; return 1; }

status() {
  local n
  for n in "${NAMES[@]}"; do
    if [ -n "$(get "$n")" ]; then echo "  stored   $n"; else echo "  MISSING  $n"; fi
  done
}

case "${1:-status}" in
  status)
    echo "Keys in the Keychain (service \"$SERVICE\"):"; status ;;
  set)
    n="${2:-}"
    if ! known "$n"; then echo "Use one of: ${NAMES[*]}"; exit 1; fi
    read -rsp "$n (hidden): " v; echo
    [ -n "$v" ] || { echo "Empty: nothing stored."; exit 1; }
    put "$n" "$v"; echo "Stored $n." ;;
  import)
    [ -f .env ] || { echo "No .env here."; exit 1; }
    moved=0
    for n in "${NAMES[@]}"; do
      line="$(grep -m1 "^${n}=" .env || true)"
      v="${line#*=}"; v="${v%\"}"; v="${v#\"}"; v="${v%\'}"; v="${v#\'}"
      if [ -n "$v" ]; then put "$n" "$v"; moved=$((moved + 1)); echo "  moved    $n"; fi
      if grep -q "^${n}=" .env; then
        grep -v "^${n}=" .env > .env.tmp && mv .env.tmp .env
      fi
    done
    chmod 600 .env
    echo "$moved key(s) moved to the Keychain; .env has no keys now."
    echo; status ;;
  *)
    echo "Usage: scripts/keys.sh [status|import|set NAME]"; exit 1 ;;
esac
