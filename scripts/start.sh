#!/usr/bin/env bash
# Starts the monitor (database, cycle, dashboard) and opens the dashboard.
# Data is kept between runs. Stop with scripts/stop.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
URL="http://localhost:8000"

say() { printf '\n%s\n' "$*"; }

if ! command -v docker >/dev/null 2>&1; then
  say "Docker is not installed. Install Docker Desktop: https://www.docker.com/products/docker-desktop/"
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  say "Docker is not running. Open Docker Desktop, wait for it to start, then run this again."
  exit 1
fi
if [ ! -f .env ]; then
  cp .env.example .env
  say "Created .env from .env.example. Fill in the keys, set RUN_MODE=live, then run this again."
  exit 1
fi
if ! grep -q '^RUN_MODE=live' .env; then
  say "RUN_MODE is not 'live' in .env. Change that line to RUN_MODE=live, then run this again."
  exit 1
fi

say "Starting: database, migrations, airports and routes, cycle, dashboard..."
if ! docker compose up -d --build --remove-orphans; then
  say "Something did not start. Status and the last lines of the setup step:"
  docker compose ps -a
  docker compose logs --tail 40 migrate
  exit 1
fi

printf '\nWaiting for the dashboard'
for _ in $(seq 1 90); do
  if curl -fsS "$URL/health" >/dev/null 2>&1; then
    printf ' ready.\n'
    if command -v open >/dev/null 2>&1; then open "$URL"; elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL"; fi
    say "Dashboard: $URL
First cycle runs now; aircraft appear within 2 minutes.
Cycle log:  scripts/logs.sh
Stop:       scripts/stop.sh"
    exit 0
  fi
  printf '.'
  sleep 2
done
say "The dashboard did not answer in 3 minutes. What happened:"
docker compose ps
docker compose logs --tail 30 migrate web
exit 1
