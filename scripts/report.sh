#!/usr/bin/env bash
# The monitor's Markdown report (database only, no API call, no key). B28.
#   scripts/report.sh            last 7 days -> runs/gfdm-report-<time>.md
#   scripts/report.sh 3          last 3 days
# Works on the Mac and on AWS (Session Manager shell, in the repository folder).
set -euo pipefail
cd "$(dirname "$0")/.."
days="${1:-7}"
mkdir -p runs
out="runs/gfdm-report-$(date -u +%Y-%m-%d-%H%M)Z.md"
docker compose exec -T web python -m app.report --days "$days" > "$out"
echo "$out ($(wc -c < "$out" | tr -d ' ') bytes)"
