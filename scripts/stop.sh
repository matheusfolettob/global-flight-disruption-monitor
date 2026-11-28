#!/usr/bin/env bash
# Stops the Global Flight Disruption Monitor (Q15). Data stays in the database for next time.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose stop
echo "Global Flight Disruption Monitor stopped. Data was kept; to start again: scripts/start.sh"
