# Provider simulator

Besides the real providers, the system has a `simulator` adapter (`app/providers/simulator/`).
It implements the same interface as a real adapter (`app/providers/base.py`) and returns the
same canonical model types, so detection, alerts and the API can be built and tested without
credentials.

## How it works

Each scenario keeps two things apart:

- **Actual trajectory** (`waypoints`): where the aircraft is, minute by minute (interpolated
  position, altitude, speed and heading).
- **What the provider reports** (`provider_updates`): status, diversion flag, reported
  destination and landing, each from a given minute on.

Keeping them apart lets us simulate the critical risk in the master file: a provider that only
confirms the diversion after landing.

All times are relative to an anchor (`SIMULATOR_ANCHOR`, or the time the worker starts).
`SIMULATOR_HEAD_START_MINUTES` moves the anchor back so the scenarios start already in progress
(demo mode, see [running locally](running-locally.md)). The simulator is deterministic: the
same anchor and the same instant always return the same data.

## Scenarios

| Scenario | Flight | What happens | Expected result |
| --- | --- | --- | --- |
| `rota_normal` | VY 9100 MAD → BCN | Normal flight | No event |
| `espera_e_retoma` | VY 9200 MAD → BCN | 3 holding laps near Barcelona, then lands at the destination | No event (holding alone is not a diversion) |
| `desvio_para_alternado` | VY 9300 MAD → BCN | Approaches Barcelona and diverts to Girona; provider flags it at t=44, still airborne | Diversion to GRO |
| `retorno_a_origem` | VY 9400 BCN → AGP | Returns to Barcelona after ~20 min | Return to origin |
| `troca_de_alternado` | VY 9500 MAD → BCN | Moves away from Barcelona toward Zaragoza, then continues to Bilbao | Diversion to BIO; inferred candidate changes from ZAZ to BIO |
| `confirmacao_tardia` | VY 9600 ALC → BCN | Diverts to Reus; provider only flags the diversion 20 min after landing | Diversion to REU; alert closes at actual landing + 30 min |
| `parada_e_segue` | VY 9700 ALC → BCN | Lands in Reus, stays 24 min on the ground and continues to Barcelona; provider never flags a diversion | Confirmed at Reus and dismissed when landing in Barcelona (Q7) |

The flights are fictional Vueling flights (`VY`) on a network around Barcelona, and
the trajectories are made up (Q23).

Each scenario's `expected` field holds that result and is used by the detection engine tests
(`tests/test_detection.py`).

## Provider interface

| Method | Use |
| --- | --- |
| `fetch_snapshots(now)` | Current state of all monitored flights (called every cycle) |
| `fetch_track(external_id, now)` | Position history (optional per provider) |
| `fetch_flight_plan(external_id, now)` | Route and alternates, if the provider offers them |
| `airports()` | Known airports, for the initial load |

Failures are raised as `ProviderTimeoutError`, `ProviderRateLimitedError` or
`ProviderUnavailableError`.

## Adding a scenario

1. Create a `Scenario` in `app/providers/simulator/scenarios.py` using `at_airport`, `between`
   and `holding`.
2. Add it to `DEFAULT_SCENARIOS`.
3. Fill in `expected` and add a test in `tests/test_simulator.py`.
