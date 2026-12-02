# Detection

Code: `app/detection/`. Pure functions: no network, no database. Two steps (B20):

1. **Clues** (`clues.find`) on the 15-minute snapshot: does the flight deserve the 2-minute
   watch? Never an alert by itself.
2. **Engine** (`engine.evaluate`) on every flight the snapshot or the watch saw: with a
   position every 2 minutes it can judge the trajectory. The jobs store the result.

## Clues (snapshot → watch)

The latest position is compared with the previous one (10 to 40 minutes older) and the
planned route. Nothing is judged within 40 nm of the origin (departure).

| Clue | When |
| --- | --- |
| `emergency` | squawk 7700, 7600 or 7500 |
| `low` | below 10,000 ft and more than 60 nm from the destination |
| `receding` | at least 5 nm farther from the destination than at the previous position |
| `off_track` | track at least 60° away from the bearing to the destination, more than 60 nm from it |
| `holding` | airborne within 40 nm of the destination in two snapshots in a row |

Thresholds: `ClueConfig` in `app/detection/config.py`. Tests: `tests/test_clues.py`.

## Engine

```mermaid
flowchart TD
    IN[Route + recent positions<br/>+ current event + provider news] --> P{Provider says<br/>another airport?}
    P -- yes --> C1[Confirmed<br/>airport from provider]
    P -- no --> G{On the ground at<br/>another airport?}
    G -- yes --> C2[Landed<br/>airport observed, time of the sighting]
    G -- no --> T{Moving away from destination<br/>and lined up with an airport?}
    T -- yes --> PO[Possible<br/>airport estimated + confidence]
    T -- no --> H{Circling, holding or<br/>going around near the destination?}
    H -- yes --> HO[Possible · holding<br/>no airport yet, FR24 asked every 10 min]
    H -- no --> N[Nothing]
    C1 --> L{Provider reports<br/>landing elsewhere?}
    C2 --> L
    PO --> L
    L -- yes --> LA[Landed] --> CL[Closed 30 min<br/>after landing]
    C2 --> CL
    PL[Landed at the planned destination,<br/>no provider confirmation] --> DI[Dismissed]
    ST[3 h without data] --> EX[Closed: no landing reported]
```

## Rules

| Rule | Result |
| --- | --- |
| FR24 actual destination differs from the planned one | **Confirmed**, basis `provider`, confidence 1.0 |
| Latest position on the ground within 3 nm of another airport | **Confirmed**, basis `observed`, confidence 0.95, and **Landed** there (time = that sighting) unless a provider already gave the landing |
| Distance to the planned destination grows at every point of the last 8 minutes (at least 4 points, at least 4 nm in total) and an airport within 200 nm is within 35° of the track | **Possible**, basis `inferred`, confidence 0.5 to 0.85 |
| Near the planned destination (40 nm): turned 300°+ in 12 min without getting 5 nm closer, or airborne there 15+ min, or a go-around (below 2,500 ft within 8 nm, then 1,500 ft higher) | **Possible**, kind `holding`, no airport yet, confidence 0.4 (go-around 0.5); providers asked every 10 min (B27) |
| A provider reports the landing away from the planned destination | **Landed**, airport and time from the provider |
| 30 minutes after the landing time | **Closed** (`post_landing_window_elapsed`) |
| Landing at the planned destination, event still Possible or Confirmed and not confirmed by a provider | **Closed** (`dismissed`): a turn that ends at the destination does not count. A landing elsewhere stays a diversion even if the flight goes on later |
| 3 hours without data (`expire`) | **Closed** (`no_landing_reported`) |
| Emergency squawk (7700, 7600, 7500) | Evidence on the event, +0.1 confidence, and the providers are asked |

The candidate airport is the origin → the event is a **return to origin**.

## Guarantees

- States only move forward: Possible → Confirmed → Landed → Closed.
- An estimated airport never replaces one a provider reported or one the aircraft was seen at.
- The same input twice changes nothing; the same evidence is stored once.
- Departures are ignored while the aircraft is within 40 nm of its origin and moving away from
  it; an aircraft waiting at the gate is never a return to origin.
- `Decision.ask_providers` says when a provider call is worth making: an open event not known
  to have landed (Possible or Confirmed, even if a provider confirmed it: the landing is still
  missing), or an emergency squawk. The jobs ask at most every 10 minutes per flight: FR24 by
  id + Wingbits autopilot, FR24 alone once a provider confirmed the airport (B26).
- Data stopping is never a landing: an aircraft on the ground stops sending, but so does one
  out of coverage. Only a provider or a sighting on the ground says it landed; a flight that
  nobody saw arriving is asked to FR24 after its expected landing (landing check, B26).

Confidence bands on screen: below 0.6 low, 0.6 to 0.8 medium, 0.8 or more high.

## Tested cases (`tests/test_detection.py`)

Normal route, standard holding near the destination, departure climb-out, waiting at the gate:
no event. Turn back to an alternate: Possible, then Landed when seen on the ground there. Return to
origin. Provider diversion → landing → closed after 30 min. Provider airport kept over an
estimate. Stop and continue: dismissed. Emergency squawk. Idempotence. Closing after 3 hours.

All thresholds are in `app/detection/config.py` and are provisional until a week of real data.
