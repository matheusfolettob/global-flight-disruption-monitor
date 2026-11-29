#!/usr/bin/env bash
# Lint and tests. No test calls a real API.
set -euo pipefail
cd "$(dirname "$0")/.."
ruff check .
ruff format --check .
pytest -q
