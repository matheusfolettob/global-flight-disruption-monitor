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

### Live, with the whole Vueling fleet

1. In `.env`:
   ```
   PROVIDER=flightradar24
   FR24_API_TOKEN=<production token>
   FR24_ENV=production
   FR24_COLLECTION=summary
   FR24_DAILY_CREDIT_CAP=15000
   POLLING_INTERVAL_MINUTES=15
   SIMULATOR_HEAD_START_MINUTES=0
   ```
2. Check once without storing anything (costs a few hundred credits: the first query looks
   4 h back to find flights already in the air):
   `docker compose run --rm worker python -m app.providers.fr24.check`.
3. `scripts/stop.sh` and `scripts/start.sh`.
4. Follow the credits at `localhost:8000/summary` (`fr24_credits_24h` and `fr24_credit_cap`)
   or in the worker log: `docker compose logs -f worker | grep credits`.

How it collects (`FR24_COLLECTION=summary`): every cycle, one flight summary light query finds
the Vueling flights of the last minutes, and the flights already known and still flying are
followed by id. Each flight costs 1 credit per cycle; with about 100 flights in the air that
is roughly 10,000 credits a day (estimate). There are no live positions in this mode, so the
map shows no aircraft; detection relies on the destination FR24 reports (`dest_icao_actual`),
and the full track (40 credits) is only fetched for flights with an open alert.

**Credit cap:** before each cycle the worker reads the credits spent in the last 24 h
(FR24 `/api/usage`, or its own estimate if higher). At `FR24_DAILY_CREDIT_CAP` it stops
collecting and the cycle shows the error "daily credit cap reached"; it resumes on its own
when the 24 h total drops. To go back to fictional data: `PROVIDER=simulator`.

### Collection method (switch in the dashboard)

The dashboard has a selector for how data is collected: Simulator, Flightradar24 only, or
Flightradar24 + OpenSky. `PROVIDER` in `.env` is only where the monitor starts; a method is
available as soon as its keys are in `.env` (`FR24_API_TOKEN`, plus the OpenSky ones for the
hybrid). Each method has its own cycle interval, which you can change next to the selector; the
credit estimate updates with it. The starting values come from `.env`:
`POLLING_INTERVAL_MINUTES` for the simulator and `FR24_INTERVAL_MINUTES` (15) for both
Flightradar24 methods, so a 1-minute demo setting for the simulator never speeds up
Flightradar24. Each Flightradar24 cycle costs about 1 credit per flight in the air, and 2
for the last read after a flight lands, because FR24 bills a flight as live only while
`flight_ended` is false (about 7,000 to 10,000 a day every 15 min). The very first cycle
looks 4 h back and pays 2 credits for every flight in that window that already landed; after
a restart the monitor continues where it stopped instead, so that cost is paid once; `FR24_DAILY_CREDIT_CAP` pauses collection whatever the interval.
The change takes effect on the next cycle (within a minute), with no restart; every cycle and every alert records the method that produced it, so
the two can be compared later (`GET /alerts?method=fr24` or `?method=hybrid`).

- **Flightradar24 only** (`fr24`, the default): full search. Every cycle (15 min) reads the
  live position of every Vueling flight in the air, so every plane is on the map and
  diversions are detected in flight. A flight with a possible or confirmed diversion is read
  again every minute (`FR24_FAST_INTERVAL_MINUTES`) until it lands. Cost: about 8 credits per
  flight in the air per cycle (about 640/h with 20 flights at night, 3,200/h with 100 by
  day), plus about 420/h for each flight followed every minute.
- **Flightradar24 + OpenSky** (`hybrid`): OpenSky positions every 2 min feed the map and the
  trajectory detection; Flightradar24 finds each flight once and then reads again only
  flights with an open event. About 1,000 FR24 credits a day plus about 2,900 OpenSky credits.

The FR24 daily cap (`FR24_DAILY_CREDIT_CAP`) applies in both. OpenSky has its own limit:
4,000 credits a day on a Standard account, reset at 00:00 UTC. The monitor reads the credits
left after each call, shows them in the dashboard and pauses positions when fewer than
`OPENSKY_CREDIT_RESERVE` (200) are left.

To make the hybrid method available (one time):

1. Create a free account at [opensky-network.org](https://opensky-network.org) and sign in.
2. Open your account page, go to **API Client** and create a client.
3. Copy its client id and client secret into `.env`:
   ```
   OPENSKY_CLIENT_ID=your-client-id
   OPENSKY_CLIENT_SECRET=your-client-secret
   ```
4. Restart: `./scripts/stop.sh` and then `./scripts/start.sh`.

Until then the dashboard shows the hybrid option as unavailable.

### Airlines

The dashboard lists the airlines monitored: add one by IATA (IB) or ICAO (IBE) code, turn it
on or off, or remove it. An airline turned off leaves the search, the map and the alerts.
With "Flightradar24 only", an airline just turned on that was not searched in the last
cycle interval gets an extra search of its own within a minute; the others wait for the next
cycle. `MONITORED_AIRLINES` in `.env` is only the starting list.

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
