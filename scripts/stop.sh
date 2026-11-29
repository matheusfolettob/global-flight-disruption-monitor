#!/usr/bin/env bash
# Stops everything. Data (flights, alerts, spending) is kept for the next start.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose stop
echo "Stopped. Data kept. Start again with scripts/start.sh"
