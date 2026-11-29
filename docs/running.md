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

Needs: Docker Desktop open, `.env` with the keys, `RUN_MODE=live`. `start.sh` checks the three
and says what is missing.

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
| `web` | `uvicorn app.web.main:app`: the dashboard and its API on http://localhost:8000 |

## Dashboard

- Status line: last cycle, the source that answered, airlines. Red when the cycle stalls.
- Map: every monitored aircraft seen in the last 10 minutes; orange = possible, magenta =
  confirmed. Map tiles come from OpenStreetMap (no key; needs internet), shown in grey so the aircraft stand out.
- Alerts: open, or the last 7 days. An estimated airport is always marked "estimated".
  Clicking an alert shows its route on the map, the timeline of changes with their reasons,
  and the evidence.
- Sources: what each paid source spent this day or month against its cap.

API docs: http://localhost:8000/api/docs. Times on screen are UTC.

## The previous system's database

The design before the baseline kept its database in the Docker volume
`global-flight-disruption-monitor_pgdata` (schema version 0006). The new monitor uses its own
volume (`..._data`) and never touches the old one. When it is no longer needed:

```bash
docker volume rm global-flight-disruption-monitor_pgdata
```

## Watch a single flight (any airline)

To test the system on a diversion happening now, find the flight on Flightradar24 and type
its **callsign** (not the flight number) in the box at the top left of the map, e.g. `RYR4AB`
or `TAP1018`. The flight is followed for 12 hours, then dropped (× removes it earlier).

- Positions come from the same OpenSky snapshot: no extra cost.
- Its route comes from Flightradar24 (1 credit), so it is a checked route (B11).
- If it is diverting, the normal rules apply: Possible after about 8 minutes of moving away
  from the planned destination, then the providers confirm it.

To monitor a whole airline instead, add its ICAO code to `MONITORED_AIRLINES` in `.env`
(e.g. `VLG,IBE,TAP`) and run `scripts/start.sh` again: the routes file is reloaded for it.
