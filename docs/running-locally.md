# Running locally

```mermaid
flowchart LR
    A[scripts/start.sh] --> B{Docker Desktop open?}
    B -- No --> B1[Warns and stops]
    B -- Yes --> C{.env exists?}
    C -- No --> C1[Creates it from .env.example]
    C -- Yes --> D
    C1 --> D[Starts the database]
    D --> E[migrate: migrations + OurAirports<br/>airports the first time]
    E --> F[worker: cycle every 15 min]
    E --> G[API]
    G --> H[Dashboard at localhost:8000]
    I[scripts/stop.sh] --> J[Stops everything; data is kept]
```

## First time

1. Install [Docker Desktop](https://www.docker.com/products/docker-desktop/) for Apple-chip
   Macs and open the app.
2. In the project folder, run `scripts/start.sh`. The first start downloads the images and the
   airport list and takes a few minutes.
3. Open the dashboard at http://localhost:8000.

The `.env` is created automatically the first time, with `PROVIDER=simulator`. While that
holds, the flights are the simulator's fictional Vueling scenarios.

## Day to day

- `scripts/start.sh` starts everything. The monitor only collects data while it is running (Q13).
- `scripts/stop.sh` stops everything. Data is kept for next time.
- With the Mac off or asleep there is no collection; those gaps are accepted (Q14).
- Only the first start after a dependency change reinstalls packages; later starts reuse the
  Docker cache.

## Simulator demo mode

At the normal pace (a cycle every 15 min), the first simulated alert appears about 30 min after
starting, and all scenarios show up in about 1 h. To see everything in a few minutes, put this in
`.env`:

```
SIMULATOR_HEAD_START_MINUTES=20
POLLING_INTERVAL_MINUTES=1
```

Run `scripts/stop.sh` and `scripts/start.sh`. The first alert appears in about 6 min, and all of
them in about 30 min. To go back to normal, set `0` and `15`.

To check that the API is up, open `localhost:8000/health`, which answers `{"status": "ok"}`. The
monitor's state is at `localhost:8000/summary`: flights tracked, active alerts, and the time
and result of the last cycle.

## Using Flightradar24

1. In `.env`, fill in `FR24_API_TOKEN` and keep `FR24_ENV=sandbox`. The sandbox token uses the
   same address and returns fixed data at no cost.
2. Check the connection without storing anything:
   `docker compose run --rm worker python -m app.providers.fr24.check`.
   It shows how many flights came back and how each one was read.
3. If it looks fine, switch to `PROVIDER=flightradar24` and run `scripts/start.sh` again.
4. For real data: a production token and `FR24_ENV=production`. Each cycle makes one live
   positions call and fetches summaries in batches of 15 flights; the full track is only
   requested when a diversion is suspected (at most 20 per cycle).

### One day of real operation (test)

To look for real diversions in a past day (last 30 days) without storing anything:

```
docker compose run --rm worker python -m app.providers.fr24.day_report --date 2026-11-27 --to BCN
```

It first shows how many flights match and the estimated cost (2 credits per flight; about
1,400 for a full Vueling day, fewer with `--to`), asks before spending, and then lists the
flights whose actual destination differs from the planned one, plus the credits spent.

The `.env` never goes to GitHub. `AEROAPI_KEY` is for package 6 (cross-check).

## If something goes wrong

- **Port 5432 in use:** a PostgreSQL is already running on the Mac. Stop it or change the
  `db` service port in `docker-compose.yml`.
- **Airports did not load:** without internet on the first start, the system starts anyway
  and tries again next time. To force it:
  `docker compose run --rm migrate python scripts/load_airports.py`.
- **See what the worker is doing:** `docker compose logs -f worker`.
