# Detection

Code: `app/detection/`. Pure functions: no network, no database. The cycle calls
`engine.evaluate` once per flight on every new position and stores the result.

```mermaid
flowchart TD
    IN[Route + recent positions<br/>+ current event + provider news] --> P{Provider says<br/>another airport?}
    P -- yes --> C1[Confirmed<br/>airport from provider]
    P -- no --> G{On the ground at<br/>another airport?}
    G -- yes --> C2[Confirmed<br/>airport observed]
    G -- no --> T{Moving away from destination<br/>and lined up with an airport?}
    T -- yes --> PO[Possible<br/>airport estimated + confidence]
    T -- no --> N[Nothing]
    C1 --> L{Provider reports<br/>landing elsewhere?}
    C2 --> L
    PO --> L
    L -- yes --> LA[Landed] --> CL[Closed 30 min<br/>after landing]
    PL[Landed at the planned destination,<br/>no provider confirmation] --> DI[Dismissed]
    ST[3 h without data] --> EX[Closed: no landing reported]
```

## Rules

| Rule | Result |
| --- | --- |
| FR24 actual destination, AeroAPI `diverted` or AeroAPI destination differs from the planned one | **Confirmed**, basis `provider`, confidence 1.0 |
| Latest position on the ground within 3 nm of another airport | **Confirmed**, basis `observed`, confidence 0.95; no landing time (only a provider gives it) |
| Distance to the planned destination grows at every point of the last 8 minutes (at least 4 points, at least 4 nm in total) and an airport within 200 nm is within 35° of the track | **Possible**, basis `inferred`, confidence 0.5 to 0.85 |
| A provider reports the landing away from the planned destination | **Landed**, airport and time from the provider |
| 30 minutes after the landing time | **Closed** (`post_landing_window_elapsed`) |
| Landing at the planned destination, event not confirmed by a provider | **Closed** (`dismissed`): a stop that continues does not count |
| 3 hours without data (`expire`) | **Closed** (`no_landing_reported`) |
| Emergency squawk (7700, 7600, 7500) | Evidence on the event, +0.1 confidence, and the providers are asked |

The candidate airport is the origin → the event is a **return to origin**.

## Guarantees

- States only move forward: Possible → Confirmed → Landed → Closed.
- An estimated airport never replaces one a provider reported or one the aircraft was seen at.
- The same input twice changes nothing; the same evidence is stored once.
- Departures are ignored while the aircraft is within 40 nm of its origin and moving away from
  it; an aircraft waiting at the gate is never a return to origin.
- `Decision.ask_providers` says when a confirmation call is worth making: an open event no
  provider confirmed yet, or an emergency squawk. The cycle decides how often.

Confidence bands on screen: below 0.6 low, 0.6 to 0.8 medium, 0.8 or more high.

## Tested cases (`tests/test_detection.py`)

Normal route, standard holding near the destination, departure climb-out, waiting at the gate:
no event. Turn back to an alternate: Possible, then Confirmed on the ground there. Return to
origin. Provider diversion → landing → closed after 30 min. Provider airport kept over an
estimate. Stop and continue: dismissed. Emergency squawk. Idempotence. Closing after 3 hours.

All thresholds are in `app/detection/config.py` and are provisional until a week of real data.
