# Database

Postgres 16 in Docker (SQLite in the tests). Migrations: `0001` (2026-12-01, B23), `0002`
(`flights.departed_at`, B25). All
times in UTC. Code: `app/storage/tables.py` (tables), `app/storage/repo.py` (every query).

```mermaid
erDiagram
    flights ||--o{ positions : "seen at"
    flights ||--o{ watches : "watched"
    flights ||--o| events : "alert"
    flights ||--o{ closure_flights : "settled"
    runs ||--o{ positions : "took"
    closure_days ||--o{ closure_flights : "has"
    flights {
        int id PK
        string fr24_id UK
        date service_date "UTC day of first_seen"
        string registration "chains the day (B21)"
        string icao24 "matches Wingbits"
        string origin_icao
        string destination_icao "planned"
        string actual_destination_icao "FR24"
        datetime first_seen
        datetime takeoff_at
        datetime landed_at
        datetime departed_at "first seen airborne by Wingbits"
        string arrived_icao "seen on the ground by Wingbits"
    }
    positions {
        int flight_id FK
        int run_id FK
        string kind "snapshot, watch, path"
        datetime observed_at
        float latitude
        float longitude
        bool on_ground
    }
    watches {
        int flight_id FK
        string reason "clue or alert"
        datetime started_at
        datetime last_clue_at
        datetime ended_at
        string end_reason
    }
    events {
        int flight_id FK
        string state "possible, confirmed, landed, closed"
        string airport_icao
        string basis "inferred, observed, provider"
        json evidence
        json history
    }
    runs {
        string job "listing, snapshot, watch, closure"
        datetime started_at
        bool ok
        json stats
        json spent "per source"
        json errors
    }
    closure_days {
        date day PK
        string airline PK
        int settled_free
        int checked
        int detected
        int missed
        int false_alarms
    }
    closure_flights {
        date day PK
        int flight_id PK
        string settled_by "chain, arrival, fr24, none"
        string chain "linked, broken, no_next, no_registration"
        string category "normal, diverted, returned, unknown"
        string outcome "detected, late, missed, false_alarm, ok, unknown"
        float lead_minutes
        float coverage_pct
    }
```

Also: `airports` (OurAirports large and medium airports, loaded on every start) and
`source_usage` (spending per source and day/month, so a restart forgets nothing).

## Keeping it small

The daily closure deletes positions older than 14 days (except those of flights with an
alert) and runs older than 30 days.

## Useful queries

```sql
-- cost per job and day
select job, started_at::date as day, count(*), sum((spent->>'fr24')::float) as fr24,
       sum((spent->>'wingbits')::float) as wingbits
from runs group by 1, 2 order by 2 desc, 1;

-- why flights were watched today
select reason, end_reason, count(*) from watches
where started_at::date = current_date group by 1, 2;
```
