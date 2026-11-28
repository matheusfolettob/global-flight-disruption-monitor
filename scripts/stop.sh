#!/usr/bin/env bash
# Para o monitor (Q15). Os dados continuam no banco para a próxima subida.
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose stop
echo "Monitor parado. Os dados ficaram guardados; para subir de novo: scripts/start.sh"
