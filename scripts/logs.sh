#!/usr/bin/env bash
# Follows the cycle's log (one line per pass, plus every alert change). Ctrl+C to leave.
cd "$(dirname "$0")/.."
docker compose logs -f --tail 50 worker
