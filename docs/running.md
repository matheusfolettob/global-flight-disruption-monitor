# Running the monitor

```mermaid
flowchart LR
    S[scripts/start.sh] --> D[(db<br/>Postgres)]
    D --> M[migrate<br/>tables, airports]
    M --> W[worker<br/>listing · snapshot · watch · closure]
    M --> WEB[web<br/>dashboard :8000]
    W --> D
    WEB --> D
    S -.opens.-> B[Browser<br/>localhost:8000]
```

## Every day

| What | Command |
| --- | --- |
| Start and open the dashboard | `scripts/start.sh` |
| Follow the worker (every listing, snapshot, watch and alert change) | `scripts/logs.sh` |
| Stop (data is kept) | `scripts/stop.sh` |
| Which API keys are stored (names only) | `scripts/keys.sh` |
| Store or replace a key | `scripts/keys.sh set FR24_API_TOKEN` |
| One run of one job now (spends like the worker) | `docker compose exec worker python -m app.worker --once snapshot` |
| Close one day now (asks before spending FR24 credits) | `docker compose exec worker python -m app.pipeline.closure --day 2026-12-02` |

Running 24/7 on AWS instead of the Mac: [cloud-aws.md](cloud-aws.md). Only one place runs at
a time: the two would spend the same quotas twice.

Needs: Docker Desktop open, the two keys in the macOS Keychain, `RUN_MODE=live` in `.env`.
`start.sh` checks them and says what is missing ([configuration](configuration.md)).

## As an app on the Mac

The dashboard can live in the Dock like an app: open http://localhost:8000 in Safari, then
**File → Add to Dock**. In Chrome: menu **Cast, save and share → Install page as app**. The
monitor itself must be running (`scripts/start.sh`) for the window to show data.

## What runs

| Service | What it does |
| --- | --- |
| `db` | Postgres 16. Data in the `pipeline` Docker volume; reachable from the Mac on port 5433 |
| `migrate` | On every start: migrations and the OurAirports table |
| `worker` | `python -m app.worker`: the four jobs on their clocks ([architecture](architecture.md)) |
| `web` | `uvicorn app.web.main:app`: the dashboard and its API on http://localhost:8000 |

## Dashboard

- Status line: when the last snapshot ran and how many of the flights expected in the air it
  saw. Red when no snapshot ran for 30 minutes.
- **Live**: every listed flight seen in the last 20 minutes. Watched flights have a dashed
  ring and their flight number; alerts are coloured by state (yellow possible, red confirmed,
  blue landed). Click a plane for its card and track, an alert for its route, timeline and
  evidence. An estimated airport is always marked "estimated".
- **History**: alerts of the last 7 days, and the flights put on watch in the last 24 h with
  the clue that put them there and why they left.
- **Coverage**: routes of the last 24 h coloured by the share of snapshots that saw the flight;
  per snapshot, flights expected in the air vs seen, and how many airline aircraft were not in
  the FR24 list.
- **Crosscheck**: the daily closure. Per day: how the flights were settled (chain, seen
  arriving, FR24, not settled), diversions and returns next to our alerts (detected and how
  many minutes before landing, late, missed), false alarms, and coverage.
- Footer: what each source spent this day or month against its cap, and each job's last run.

API docs: http://localhost:8000/api/docs. Times on screen are UTC.

## Older databases

Each design kept its own Docker volume and never touches the others. When they are no longer
needed:

```bash
docker volume rm global-flight-disruption-monitor_data     # OpenSky baseline (2026-11-29)
docker volume rm global-flight-disruption-monitor_pgdata   # first design
```
