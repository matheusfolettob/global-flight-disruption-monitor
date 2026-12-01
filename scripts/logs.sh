#!/usr/bin/env bash
# Follows the worker's log (one line per job run, plus every watch and alert change).
# Ctrl+C to leave.
cd "$(dirname "$0")/.."
docker compose logs -f --tail 50 worker
