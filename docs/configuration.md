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
| `OPENSKY_CLIENT_ID`, `OPENSKY_CLIENT_SECRET` | OpenSky (positions, free) | opensky-network.org > Account > API client |
| `WINGBITS_API_KEY` | Wingbits (positions, free for station owners) | wingbits.com > Developers > API key |
| `FR24_API_TOKEN` | Flightradar24 API Explorer (routes, confirmation, daily crosscheck) | fr24api.flightradar24.com > Key management |
| `AEROAPI_KEY` | FlightAware AeroAPI (confirmation) | flightaware.com/aeroapi/portal > API Keys |

```bash
scripts/keys.sh                 # which keys are stored (never prints a value)
scripts/keys.sh set FR24_API_TOKEN   # store or replace one key (typing is hidden)
scripts/keys.sh import          # one time: move keys still written in .env to the Keychain
```

## Settings (`.env`)

Only the lines you want to change; every setting has a default.

| Setting | Default | Meaning |
| --- | --- | --- |
| `RUN_MODE` | `simulator` | `live` to run against the real sources (start.sh requires it) |
| `MONITORED_AIRLINES` | `VLG` | ICAO codes, comma separated |
| `LOG_LEVEL` | `INFO` | |
| `OPENSKY_INTERVAL_SECONDS` | `120` | cycle interval |
| `OPENSKY_BBOX` | empty (world) | `lamin,lomin,lamax,lomax` |
| `WINGBITS_BBOX` | `27,-19,62,33` | area used only if OpenSky fails |
| `SCOPE_MIN_ROUTES` | `10` | coverage scope: routes crossing a cell (B13) |
| `SCOPE_MIN_FLIGHTS_PER_DAY` | `3` | coverage scope: flights seen per day in a cell (B13) |
| `ROUTES_URL` | VRS routes file | daily routes file (a hint only, B11) |
| `FR24_DAILY_CREDIT_CAP` | `1900` | FR24 credits a day, all uses together (plan: 60,000 a month) |
| `FR24_CAP_OVERRIDES` | empty | one-off cap for a UTC day: `2026-11-29:7300` |
| `CROSSCHECK_HOUR_UTC` | `3` | when the daily crosscheck of the previous UTC day runs (B15) |
| `CROSSCHECK_MAX_CREDITS` | `1500` | FR24 credits the crosscheck may spend in one run |
| `CROSSCHECK_FIRST_DAY` | empty | UTC days before this one (YYYY-MM-DD) are not checked automatically; set by `cloud-start.sh` to the day after the first start (B18) |
| `AEROAPI_MONTHLY_CAP_USD` | `4.50` | |
