#!/usr/bin/env bash
# Starts the monitor on the AWS machine (B18). The cloud counterpart of scripts/start.sh.
#
# Run by the gfdm systemd service at every boot. After a merge on GitHub, on the machine:
#   sudo systemctl restart gfdm        (pulls main, rebuilds, restarts; log: journalctl -u gfdm)
#
# Keys come from AWS Systems Manager Parameter Store (/gfdm/NAME, SecureString), read with the
# machine's IAM role. They are exported to this shell for docker compose and never written to
# a file. Nothing here prints a key.
set -euo pipefail
cd "$(dirname "$0")/.."
export PATH="$PATH:/snap/bin:/usr/local/bin"

say() { printf '\n%s\n' "$*"; }

# 1. Latest main (the machine only runs what was merged).
git pull --ff-only -q || say "git pull failed: starting with the code already on the machine."

# 2. Region and public IP from the instance metadata (IMDSv2).
tok="$(curl -fsS -X PUT http://169.254.169.254/latest/api/token \
  -H 'X-aws-ec2-metadata-token-ttl-seconds: 60')"
md() { curl -fsS -H "X-aws-ec2-metadata-token: $tok" "http://169.254.169.254/latest/meta-data/$1"; }
REGION="$(md placement/region)"
IP="$(md public-ipv4 || true)"

# 3. Settings: the same single .env as on the Mac, plus the cloud compose file.
if [ ! -f .env ]; then
  printf 'RUN_MODE=live\nMONITORED_AIRLINES=VLG\nAPP_ENV=aws\n' > .env
  chmod 600 .env
  say "Created .env with the defaults (Vueling, live)."
fi
grep -q '^COMPOSE_FILE=' .env || echo 'COMPOSE_FILE=docker-compose.yml:deploy/aws/compose.yml' >> .env
if ! grep -q '^RUN_MODE=live' .env; then
  say "RUN_MODE is not 'live' in .env. Fix that line, then: sudo systemctl restart gfdm"
  exit 1
fi
KEYS=(FR24_API_TOKEN WINGBITS_API_KEY)
if grep -qE "^($(IFS='|'; echo "${KEYS[*]}"))=." .env; then
  say "There are keys written in .env. Keys belong in Parameter Store (/gfdm/NAME); remove them from .env."
  exit 1
fi

# 4. Keys and the dashboard password from Parameter Store.
if ! params="$(aws ssm get-parameters-by-path --region "$REGION" --path /gfdm \
    --with-decryption --query 'Parameters[].[Name,Value]' --output text 2>/dev/null)"; then
  say "Could not read Parameter Store /gfdm in $REGION.
Check that the instance has the IAM role gfdm-ec2 (docs/cloud-aws.md, step 3)."
  exit 1
fi
found=" "
while IFS=$'\t' read -r name value; do
  n="${name#/gfdm/}"
  case "$n" in
    FR24_API_TOKEN|WINGBITS_API_KEY|DASHBOARD_PASSWORD|DASHBOARD_USER|GFDM_DOMAIN|ALERT_EMAIL_TO|ALERT_EMAIL_FROM)
      export "$n=$value"; found+="$n " ;;
  esac
done <<< "$params"
unset params
missing=()
for k in "${KEYS[@]}"; do [[ "$found" == *" $k "* ]] || missing+=("$k"); done
[ ${#missing[@]} -eq 0 ] || say "Not in Parameter Store (those sources stay off): ${missing[*]}"
if [ -z "${DASHBOARD_PASSWORD:-}" ]; then
  say "Missing /gfdm/DASHBOARD_PASSWORD in Parameter Store: the dashboard needs a password."
  exit 1
fi

# 5. Public address: <ip-with-dashes>.sslip.io unless /gfdm/GFDM_DOMAIN names a domain.
if [ -z "${GFDM_DOMAIN:-}" ]; then
  [ -n "$IP" ] || { say "This machine has no public IPv4 (enable it, docs/cloud-aws.md step 4)."; exit 1; }
  GFDM_DOMAIN="${IP//./-}.sslip.io"
fi
export GFDM_DOMAIN DASHBOARD_USER="${DASHBOARD_USER:-gfdm}"
# For the alert e-mails (B29): SES in this region, and the dashboard link in each e-mail.
export AWS_REGION="$REGION" DASHBOARD_URL="https://$GFDM_DOMAIN"
DASHBOARD_HASH="$(docker run --rm caddy:2-alpine caddy hash-password --plaintext "$DASHBOARD_PASSWORD")"
export DASHBOARD_HASH
unset DASHBOARD_PASSWORD

# 6. Alert e-mails (B29): the worker calls SES from inside a container with the machine's role,
#    which needs the instance metadata reachable one network hop further (hop limit 2).
if [ -n "${ALERT_EMAIL_TO:-}" ]; then
  say "Alert e-mails on (to: ${ALERT_EMAIL_TO}). If none arrive, check docs/cloud-aws.md, 'Alert e-mails'."
else
  say "Alert e-mails off (no /gfdm/ALERT_EMAIL_TO in Parameter Store)."
fi

# 7. Up.
say "Starting: database, migrations, worker, dashboard, HTTPS door..."
docker compose up -d --build --remove-orphans
for _ in $(seq 1 90); do
  if curl -fsS http://127.0.0.1:8000/health >/dev/null 2>&1; then
    say "Running. Dashboard: https://$GFDM_DOMAIN  (user: $DASHBOARD_USER)
The HTTPS certificate can take a minute on the first start.
Worker log: scripts/logs.sh"
    exit 0
  fi
  sleep 2
done
say "The dashboard did not answer in 3 minutes:"
docker compose ps
docker compose logs --tail 30 migrate web
exit 1
