#!/usr/bin/env bash
# Starts the whole Global Flight Disruption Monitor on the Mac (Q13, Q15): database, worker,
# API and dashboard. Data is kept between starts.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker not found. Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "Docker Desktop is not running. Open the app and run this command again."
  exit 1
fi
if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Created .env from .env.example. Add the provider keys to it when you have them."
fi

# --build only rebuilds what changed: dependencies stay cached (see Dockerfile).
docker compose up -d --build

echo
echo "Global Flight Disruption Monitor is running."
echo "  Dashboard: http://localhost:8000"
echo "  API:       http://localhost:8000/health"
echo "To stop: scripts/stop.sh"
