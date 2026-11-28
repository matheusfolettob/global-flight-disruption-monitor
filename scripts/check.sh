#!/usr/bin/env bash
# Local check before opening a PR (the project runs without GitHub Actions, decision D6).
#
# Usage:
#   scripts/check.sh                 # lint, formatting and tests without a database
#   TEST_DATABASE_URL=postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm_test scripts/check.sh
#                                    # includes the schema tests (use a disposable database)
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
  echo "Note: TEST_DATABASE_URL is not set; the schema tests were skipped."
  echo "With Docker Compose running: docker compose exec db createdb -U gfdm gfdm_test"
  echo "then TEST_DATABASE_URL=postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm_test scripts/check.sh"
fi
