# Architecture: the lean baseline

Decided on 2026-11-29. Replaces the previous collection design (Flightradar24 full search,
1-minute follow-ups, collection methods switched in the dashboard), which cost far more than
the plan allows and produced too many errors. That code stays in the `main` branch history.

## Principle

Each step uses the cheapest source that answers it. Paid sources are only called for flights
that are already suspected of a diversion.

## Flow

```mermaid
flowchart TD
    subgraph S[External sources]
        OS[OpenSky + Wingbits<br/>positions, free]
        RT[Routes file VRS<br/>community data, a hint only]
        CF[FR24 + AeroAPI + Wingbits path<br/>suspects only]
    end

    A[Collect positions<br/>every 2 min, filter monitored callsigns]
    B[Identify the flight<br/>once per flight: origin and planned destination]
    C[Detect<br/>trajectory, squawk, landing elsewhere]
    D{Suspect?}
    G{Route checked<br/>with FR24?}
    H[Check the route with FR24<br/>1 credit per suspect]
    K[Route corrected<br/>no alert]
    L[Held<br/>no alert, retry in 10 min]
    E[Confirm<br/>actual destination, diverted flag, track]
    F[Alert and dashboard<br/>Possible, Confirmed, Landed, Closed]
    X[Nothing to store]

    OS --> A
    A --> B
    RT --> B
    B --> C
    C --> D
    D -- no --> X
    D -- yes --> G
    G -- yes --> E
    G -- no --> H
    H -- same route --> E
    H -- other route --> K
    H -- no answer --> L
    CF --> E
    E --> F
```

## Where each piece of information comes from

The rule (B11): **no alert is opened on information from a weak source alone.**

| Information | Source | Strength | Checked by |
| --- | --- | --- | --- |
| Position, altitude, speed, heading, squawk | OpenSky (world) and Wingbits (Brazil, by region), the newest of the two per aircraft | strong where received; coverage differs by region (Coverage tab) | the two compared every cycle (B12) |
| Origin and planned destination, normal flights | routes file (VRS standing data, matched on callsign) | **weak**: Vueling reuses callsigns; 3 of 3 wrong on 2026-11-29 | shown as "unverified" on the map |
| Origin and planned destination, suspects | Flightradar24 flight summary (the airline's flight data) | strong | route check before any alert |
| Estimated alternate | our trajectory rule | medium: only as good as the planned destination | needs a checked route |
| Diversion confirmed | FR24 `dest_icao_actual`, AeroAPI `diverted` flag, aircraft on the ground at another airport | strong | — |
| AeroAPI destination differs, no flag | AeroAPI | counts only on a checked route with the same origin | otherwise `route_mismatch`, ignored |
| Landing | FR24 landing time, aircraft on the ground | strong | — |

Every cycle stores its route checks (`cycles.route_checks`: checked, corrected, held), and the
dashboard footer shows the last 24 hours.

## Daily crosscheck (B15)

```mermaid
flowchart LR
    A[03:00 UTC] --> B[FR24 summary of every Vueling flight of yesterday<br/>15-min windows, ~2 credits per flight]
    B --> C{FR24 verdict}
    C --> D[diverted / returned / normal]
    D --> E[Next to our alert and positions]
    E --> F[detected + minutes before landing<br/>late / missed / false alarm / ok<br/>% of the flight seen]
    F --> G[Crosscheck tab]
```

## Coverage scope (B13)

```mermaid
flowchart LR
    R[Routes of the monitored airlines] --> P[Planned cells]
    O[Monitored flights seen, 7 days] --> Q[Observed cells]
    P --> S{At least 10 routes<br/>or 3 flights a day?}
    Q --> S
    S -- yes --> C[Cell in scope]
    S -- no --> N[Ignored: nobody we monitor flies there]
    C --> K[Every cycle, free: OpenSky aircraft high/low,<br/>monitored lost and found]
    K --> T[Test cells with Wingbits, 80 per request]
    T --> V{3 agreeing tests}
    V --> V1[OpenSky covers: no Wingbits]
    V --> V2[Wingbits adds: collected every 2 min]
    V --> V3[Nobody sees: suspects go to FR24]
```

Tables: `cells` (scope, rebuilt hourly), `cell_flights` (monitored flight per cell, day and
source), `cell_hours` (OpenSky counts and lost/found per cell and hour; kept 14 days).
`cell_status` holds each cell's validated status, last test and next test (B14).
`GET /api/scope?hours=24` returns it; the Coverage tab draws it on a world map.

## Steps

| Step | Runs | Source | Produces |
| --- | --- | --- | --- |
| Collect positions | every 2 min | OpenSky (whole world, 4 credits) and Wingbits in the cells where tests show it adds (B14) | position, altitude, speed, heading, squawk, on-ground, per monitored flight |
| Identify the flight | once per flight | daily routes file, looked up locally (free); FR24 flight summary light (1 credit) when missing or implausible | flight record: callsign, airline, flight number, origin, planned destination, route source |
| Detect | every new position | internal rules | nothing, or a suspect with estimated airport, confidence and evidence |
| Check the route | suspects whose route came from the routes file | FR24 flight summary light (1 credit) | route verified, corrected (no alert) or held (no alert) |
| Confirm | Possible events only | FR24 `dest_icao_actual`, AeroAPI `diverted`, Wingbits path, aircraft on the ground at another airport | **Confirmed** or dismissed |
| Close | per event | FR24 landing time | closed 30 min after landing, or 3 h after the last data |

## Data

| Table | Holds |
| --- | --- |
| `flights` | one record per flight and where its route came from |
| `positions` | monitored flights only; kept 7 days, longer when the flight has an event |
| `events` | state, airport, confidence, evidence and history |
| `source_usage` | calls and credits per source per day |

## Cost

| Source | Use | Monthly cost |
| --- | --- | --- |
| OpenSky | world snapshot every 2 min (2,880 of 4,000 daily credits) | free |
| Wingbits | participant plan, 30,000 requests: ~26,000 for testing and collecting cells (B14), the rest for suspects | free |
| Routes file | planned routes, downloaded once a day | free |
| Flightradar24 Explorer | suspects and missing routes | US$ 9 |
| AeroAPI Personal | suspects only, capped at US$ 4.50 | free tier |

## Open questions

- ~~Wingbits area and batch counting~~ answered on the first real run: 150 nm per query, a
  batch counts as one request. OpenSky is the primary position source (decision B8).
- When FR24 fills `dest_icao_actual` in a real diversion: during the flight or after landing.
- ~~Quality of the routes file~~ answered on 2026-11-29: not good enough to alert on (3 of 3
  suspects had a wrong route). It stays as a free hint; suspects are checked with FR24 (B11).
- First version: Vueling only, or all monitored airlines.
