#!/usr/bin/env bash
# Sobe o monitor inteiro no Mac (Q13, Q15): banco, worker, API e painel.
# Os dados ficam guardados entre uma subida e outra.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker não encontrado. Instale o Docker Desktop: https://www.docker.com/products/docker-desktop/"
  exit 1
fi
if ! docker info >/dev/null 2>&1; then
  echo "O Docker Desktop não está aberto. Abra o app e rode este comando de novo."
  exit 1
fi
if [[ ! -f .env ]]; then
  cp .env.example .env
  echo "Criei o .env a partir do .env.example. Coloque as chaves dos provedores nele quando tiver."
fi

# --build só refaz o que mudou: as dependências ficam em cache (ver Dockerfile).
docker compose up -d --build

echo
echo "Monitor no ar."
echo "  Painel: http://localhost:8501"
echo "  API:    http://localhost:8000/health"
echo "Para parar: scripts/stop.sh"
