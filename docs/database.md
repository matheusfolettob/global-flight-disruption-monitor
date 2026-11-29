# Database

Postgres 16 (`db` service in docker-compose locally, a managed Postgres in the cloud).
Schema in `app/storage/tables.py`, migrations in `migrations/` (Alembic), every read and
write in `app/storage/repo.py`. All times in UTC.

```mermaid
erDiagram
    FLIGHTS ||--o{ POSITIONS : has
    FLIGHTS ||--o| EVENTS : "may have one"
    AIRPORTS ||..o{ EVENTS : "airport_icao"
    FLIGHTS {
        int id PK
        string callsign "unique with service_date"
        date service_date
        string flight_number
        string origin_icao
        string destination_icao "planned"
        string route_source "routebook or fr24"
        bool route_plausible
        string fr24_id
    }
    POSITIONS {
        int id PK
        int flight_id FK
        string source "opensky, wingbits..."
        timestamp observed_at "unique with flight and source"
        float latitude
        float longitude
        bool on_ground
        int altitude_ft
        string squawk
    }
    EVENTS {
        int id PK
        int flight_id FK "one per flight"
        string state "possible, confirmed, landed, closed"
        string kind "diversion, return_to_origin"
        string airport_icao
        string basis "inferred, observed, provider"
        float confidence
        json evidence
        json history "every change with its reasons"
    }
    SOURCE_USAGE {
        string source PK
        string period_key PK "2026-11-29 or 2026-11"
        float used
        float limit
    }
    AIRPORTS {
        string icao PK
        string iata
        string name
        float latitude
        float longitude
    }
```

| Table | Kept | Why |
| --- | --- | --- |
| `flights` | always | one row per callsign and UTC day; the route is filled once and never looked up again |
| `positions` | 7 days, longer for flights with an event (`repo.prune_positions`) | the detection reads the last minutes; event tracks stay for review |
| `events` | always | state, airport and its basis, evidence, and a history of every change |
| `source_usage` | always | what each source spent this day or month, so a restart never resets a cap |
| `airports` | reloaded on start | OurAirports large and medium airports with an ICAO code |

## Commands

```bash
docker compose up db -d             # Postgres on localhost:5432
alembic upgrade head                # create or update the tables (uses DATABASE_URL)
python -m app.storage.airports      # load OurAirports (public CSV, no key)
```

`docker compose up` runs the `migrate` service first (migrations + airports), then the app.
For commands run on the Mac itself, outside Docker, `DATABASE_URL` points at `localhost`
instead of `db`.

## Later tables

| Table | Migration | What |
| --- | --- | --- |
| `cycles.route_checks` | 0004 | route checks per cycle (B11) |
| `cycles.coverage` | 0005 | Wingbits requests and grid counts per cycle |
| `cells`, `cell_flights`, `cell_hours` | 0006 | coverage scope and what each source saw per cell (B13) |
| `cell_status` | 0007 | validated coverage status per cell (B14) |
| `crosscheck_runs`, `crosscheck_flights` | 0008 | daily crosscheck against FR24 (B15) |
