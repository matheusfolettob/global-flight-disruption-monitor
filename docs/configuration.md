# Configuration

Two places, nothing else:

| What | Where | How to change |
| --- | --- | --- |
| **Keys** (API credentials) | macOS Keychain, service `gfdm` | `scripts/keys.sh` |
| **Settings** (everything else) | one `.env` file in the project folder, no keys in it | edit `.env`, then `scripts/stop.sh` and `scripts/start.sh` |

`scripts/start.sh` creates `.env` with the defaults when it is missing, refuses to start if a
key is written in it, and reads the keys from the Keychain each time it starts the containers.
On AWS the keys come from Parameter Store (`/gfdm/NAME`) and `.env` lives on the machine
([cloud-aws.md](cloud-aws.md)).

## Keys (`scripts/keys.sh`)

| Name | Source | Where to get it |
| --- | --- | --- |
| `FR24_API_TOKEN` | Flightradar24 API Explorer (list of flights, confirmation, closure) | fr24api.flightradar24.com > Key management |
| `WINGBITS_API_KEY` | Wingbits (positions, free for station owners) | wingbits.com > Developers > API key |

```bash
scripts/keys.sh                      # which keys are stored (never prints a value)
scripts/keys.sh set FR24_API_TOKEN   # store or replace one key (typing is hidden)
```

Keys of sources no longer used (OpenSky, AeroAPI) can stay in the Keychain; nothing reads them.

## Settings (`.env`)

Only the lines you want to change; every setting has a default.

| Setting | Default | Meaning |
| --- | --- | --- |
| `RUN_MODE` | `off` | `live` lets the worker call the sources (start.sh requires it) |
| `MONITORED_AIRLINES` | `VLG` | ICAO codes, comma separated |
| `LOG_LEVEL` | `INFO` | |
| `LISTING_EVERY_MINUTES` | `30` | FR24 list of flights (B19) |
| `LISTING_LAG_MINUTES` | `10` | the list stops this far behind now |
| `LISTING_BACKFILL_HOURS` | `3` | after a stop, the list never goes further back |
| `FR24_LANDING_CHECK` | `all` | flights Wingbits did not see arriving, asked to FR24 after their expected landing (B26): `all` (calibration), `unclear` (only when the free guess cannot tell), `off` |
| `FR24_DAILY_CREDIT_CAP` | `1900` | FR24 credits a day, all uses together (plan: 60,000 a month) |
| `FR24_CAP_OVERRIDES` | empty | one-off cap for a UTC day: `2026-12-01:3000` |
| `SNAPSHOT_EVERY_MINUTES` | `15` | Wingbits look at the network (B20) |
| `WATCH_EVERY_MINUTES` | `2` | Wingbits look at the watched flights (B20) |
| `WATCH_CLEAR_MINUTES` | `45` | a watched flight with no clue and no alert for this long leaves the watch |
| `WINGBITS_MONTHLY_REQUESTS` | `30000` | |
| `CLOSURE_HOUR_UTC` | `10` | the previous UTC day is closed after this hour (B21) |
| `CLOSURE_MAX_CREDITS` | `400` | FR24 credits one closure may spend |
| `ALERT_EMAIL_TO` | empty | alert e-mails (B29): recipients, comma separated; on AWS from Parameter Store `/gfdm/ALERT_EMAIL_TO` |
| `ALERT_EMAIL_FROM` | empty | sender verified in Amazon SES; on AWS `/gfdm/ALERT_EMAIL_FROM`. E-mails are off while either is empty |
| `AWS_REGION` | `us-east-2` | SES region (cloud-start.sh sets the machine's) |
| `DASHBOARD_URL` | empty | dashboard address for the e-mail's link (cloud-start.sh sets it) |
