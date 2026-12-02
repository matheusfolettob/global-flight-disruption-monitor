# Architecture: FR24 list + Wingbits positions

Decided on 2026-12-01 (B19–B24). Replaces the OpenSky baseline of 2026-11-29, kept in the
branch `archive/v1-opensky-2026-11-29`.

## Principle

FR24 says **which flights exist and where they go**; Wingbits says **where they are**. Both are
asked as little as possible: every flight is listed once, the whole network is looked at every
15 minutes, and only flights with a clue are followed closely.

## Flow

```mermaid
flowchart TD
    L[Listing · every 30 min<br/>FR24 summary light, operating_as=VLG<br/>1 credit per flight, once]
    F[(flights<br/>route, registration, hex, takeoff)]
    S[Snapshot · every 15 min<br/>Wingbits, route cells of flights in the air<br/>1-3 requests]
    C{Clue?<br/>emergency · low · receding<br/>off track · holding}
    W[Watch · every 2 min<br/>Wingbits, one box per watched flight<br/>1 request for all]
    E[Detection engine<br/>trajectory, on the ground elsewhere]
    K[Confirmation<br/>FR24 by id + Wingbits autopilot<br/>at most every 10 min]
    A[Alert<br/>Possible → Confirmed → Landed → Closed]
    D[Closure · next day 10:00 UTC<br/>chain each aircraft's flights<br/>FR24 only where the chain breaks]
    LC[Landing check · in the snapshot<br/>flights nobody saw arrive<br/>FR24 by id after the expected landing]
    X[Nothing more]

    L --> F --> S --> C
    C -- no --> X
    C -- yes --> W --> E
    S --> E
    S --> LC --> E
    E -- possible --> K --> A
    E -- on the ground elsewhere --> A
    F --> D
    A --> D
```

## Where each piece of information comes from

| Information | Source | Notes |
| --- | --- | --- |
| Which flights the airline operates | FR24 flight summary light (`operating_as`) | every 30 min, 10 min behind real time |
| Origin and planned destination | FR24 (the airline's flight data) | strong; no community routes file any more |
| Registration, transponder hex, aircraft type | FR24 | hex matches Wingbits; registration chains the day |
| Position, altitude, speed, heading, squawk | Wingbits | snapshot every 15 min; watched flights every 2 min |
| Autopilot selected altitude/heading, emergency | Wingbits `/flights/{hex}` | confirmation only |
| Diversion confirmed | FR24 `dest_icao_actual`, or the aircraft seen on the ground at another airport | FR24 often fills it only at landing |
| What really happened (closure) | the chain (next flight of the same aircraft), our arrival, FR24 for the rest | daily |

## Budget (Vueling, ~600 flights a day in winter, ~730 in summer)

| Source | Use | Per day | Per month | Plan |
| --- | --- | --- | --- | --- |
| FR24 | listing | ~650 credits | | |
| FR24 | confirmations, until each alert's landing is known | ~50 | | |
| FR24 | landing check (`FR24_LANDING_CHECK=all`, calibration) | ~400–600 | | |
| FR24 | closure (broken chains only; less once the landing check runs) | ~50–150 | | |
| **FR24** | | **~1,300–1,450** | **~40,000** | 60,000 (cap 1,900 a day) |
| Wingbits | snapshot, 1–3 requests × 96 | ~290 requests | | |
| Wingbits | watch, 1 request every 2 min while anything is watched (~6 h a day assumed) | ~180 | | |
| **Wingbits** | | **~470** | **~14,000** | 30,000 |

Estimates to check against the stored `runs.spent` after the first days. If Wingbits runs
ahead of the month, the watch slows down on its own (B20).

## Jobs (`app/worker.py`)

| Job | Clock | Module | Writes |
| --- | --- | --- | --- |
| listing | `LISTING_EVERY_MINUTES` (30) | `app/pipeline/listing.py` | `flights` |
| snapshot | `SNAPSHOT_EVERY_MINUTES` (15) | `app/pipeline/snapshot.py` | `positions` (snapshot), `watches`, `events` |
| watch | `WATCH_EVERY_MINUTES` (2) | `app/pipeline/watch.py` | `positions` (watch, path), `events`, `watches` |
| closure | hourly, acts once a day after `CLOSURE_HOUR_UTC` (10) | `app/pipeline/closure.py` | `closure_days`, `closure_flights` |

Every run writes a row in `runs` (counts, cost per source, errors). A failing source never
stops the worker: the error is stored with the run and the next run tries again (the listing
keeps its window until it succeeds).

## Known limits

- A flight is listed 10 to 40 minutes after FR24 first sees it; the snapshot meanwhile counts
  it as `unlisted`. One still unlisted after a listing covered it is a real miss of the
  operator search: the snapshot looks it up by callsign and adds it (B25). The counts are in
  each snapshot's stats (`unlisted_count`, `unlisted_looked_up`, `unlisted_added`).
- A diversion decided on the approach can show up only at the next snapshot (up to 15 min
  late). The closure measures this ("late"); METAR (phase 2) is the planned answer.
- The airborne window is estimated from FR24's times and the route length; it decides which
  flights the snapshot looks for and how coverage is counted, not the outcome of the closure.
- Wingbits sees only where it has receivers; the Coverage tab shows the routes it misses.
- Every alert keeps its whole track: the Wingbits path is fetched when it opens and again when
  it lands or closes (B27).
- A flight that stops sending data may have landed or left coverage. Only FR24 or a sighting
  on the ground says it landed: the landing check asks FR24 about every flight nobody saw
  arriving, after its expected landing (B26).
