# Running the monitor

```mermaid
flowchart LR
    S[scripts/start.sh] --> D[(db<br/>Postgres)]
    D --> M[migrate<br/>tables, airports, routes]
    M --> W[worker<br/>cycle every 2 min]
    M --> WEB[web<br/>dashboard :8000]
    W --> D
    WEB --> D
    S -.opens.-> B[Browser<br/>localhost:8000]
```

## Every day

| What | Command |
| --- | --- |
| Start and open the dashboard | `scripts/start.sh` |
| Follow the cycle (one line per pass, every alert change) | `scripts/logs.sh` |
| Stop (data is kept) | `scripts/stop.sh` |
| Which API keys are stored (names only) | `scripts/keys.sh` |
| Store or replace a key | `scripts/keys.sh set FR24_API_TOKEN` |
| Check one day against FR24 now (asks first) | `docker compose exec crosscheck python -m app.crosscheck --day 2026-11-29` |

Running 24/7 on AWS instead of the Mac: [cloud-aws.md](cloud-aws.md).

Needs: Docker Desktop open, the keys in the macOS Keychain, `RUN_MODE=live` in `.env`.
`start.sh` checks them and says what is missing ([configuration](configuration.md)).

## As an app on the Mac

The dashboard can live in the Dock like an app: open http://localhost:8000 in Safari, then
**File → Add to Dock**. It opens in its own window with its own icon. In Chrome: menu
**Cast, save and share → Install page as app**. The monitor itself must be running
(`scripts/start.sh`) for the window to show data.

## What runs

| Service | What it does |
| --- | --- |
| `db` | Postgres 16. Data in the `data` Docker volume; reachable from the Mac on port 5433 |
| `migrate` | On every start: migrations, OurAirports, the routes file for the monitored airlines |
| `worker` | `python -m app.cycle`: positions → routes → detection → confirmation, every 2 minutes |
| `crosscheck` | `python -m app.crosscheck`: after 03:00 UTC, the previous day vs FR24 (B15) |
| `web` | `uvicorn app.web.main:app`: the dashboard and its API on http://localhost:8000 |

## Dashboard

- Status line: last cycle, the source that answered, airlines. Red when the cycle stalls.
- Live: D3 world map, every monitored aircraft seen in the last 10 minutes; yellow =
  possible, red = confirmed, blue = landed. Clicking a plane shows its card and track.
- Alerts: open, or the last 7 days. An estimated airport is always marked "estimated".
  Clicking an alert shows its route on the map, the timeline of changes with their reasons,
  and the evidence.
- Sources: what each paid source spent this day or month against its cap.
- Coverage: world map of the cells where the monitored airlines fly, coloured by who sees
  them (OpenSky covers / Wingbits adds / nobody sees / testing); click a cell for details.
- Crosscheck: one line per day; for each, FR24's diversions and returns next to our alerts
  (detected and how many minutes before landing, late, missed), false alarms, and how much of
  each flight the free sources saw.

API docs: http://localhost:8000/api/docs. Times on screen are UTC.

## The previous system's database

The design before the baseline kept its database in the Docker volume
`global-flight-disruption-monitor_pgdata` (schema version 0006). The new monitor uses its own
volume (`..._data`) and never touches the old one. When it is no longer needed:

```bash
docker volume rm global-flight-disruption-monitor_pgdata
```
