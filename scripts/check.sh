#!/usr/bin/env bash
# Checagem local antes de abrir um PR (o projeto roda sem GitHub Actions, decisão D6).
#
# Uso:
#   scripts/check.sh                 # lint, formatação e testes sem banco
#   TEST_DATABASE_URL=postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm_test scripts/check.sh
#                                    # inclui os testes de schema (use um banco descartável)
set -euo pipefail
cd "$(dirname "$0")/.."

echo "==> ruff check"
ruff check .
echo "==> ruff format --check"
ruff format --check .
echo "==> pytest"
pytest -q

if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
  echo
  echo "Aviso: TEST_DATABASE_URL não definido; os testes de schema foram pulados."
  echo "Com o Docker Compose rodando: docker compose exec db createdb -U gfdm gfdm_test"
  echo "e depois TEST_DATABASE_URL=postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm_test scripts/check.sh"
fi
