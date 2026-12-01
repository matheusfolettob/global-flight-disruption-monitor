# API clients

One module per source in `app/sources/`, all returning the models in `app/sources/models.py`
(feet, knots, ft/min, UTC). The jobs that use them are in `app/pipeline/`. No test calls a
real API: every test uses recorded responses (`tests/conftest.py`, `tests/test_pipeline.py`).

## Common behaviour

| Concern | How |
| --- | --- |
| Errors | `AuthError` (401/403), `QuotaExceeded` (402/429, or our own budget), `Unavailable` (timeout, network, 5xx), `BadRequest` (other 4xx). All are `SourceError`. |
| Budget | `Budget` holds one bucket per source (day or month). A client calls `check` before a paid call and `charge` after; `usage()` syncs with the source's own count (the worker does it hourly). `pace()` says how far ahead of the month a monthly bucket is. |
| Rate limits | `RateLimiter` waits inside the one-minute window: FR24 10/min, Wingbits 12/min (updated from `/v1/account/usage`). |
| Config | Only environment variables (`app/config.py`), so the same image runs locally and in the cloud. |

## Flightradar24 — `app/sources/fr24.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `summaries_by_operator(airline, since, until)` | `GET /api/flight-summary/light?operating_as=&flight_datetime_from=&flight_datetime_to=`, 15-minute windows matched on `first_seen`; a full window (20 rows) asked again in halves, down to 5 min | `list[FlightSummary]` | 1 per live flight, 2 per ended, 1 per empty window |
| `summaries_by_ids(ids)` | `...?flight_ids=` (15 per call) | `list[FlightSummary]` | same |
| `usage(period)` | `GET /api/usage?period=24h` | credits by endpoint | free |

`FlightSummary.diverted_to` is the actual destination when it differs from the planned one.

## Wingbits — `app/sources/wingbits.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `usage()` | `GET /v1/account/usage` | plan, per-minute limit, quota, `max_area_nm` | free |
| `flights_batch(areas)` | `POST /v1/flights` [{alias, by: box\|radius, la, lo, w, h or rad, unit: nm}], 80 per request | `{alias: [AircraftState]}` | 1 per request |
| `flight(hex)` | `GET /v1/flights/{hex}` | state + `AutopilotState` (selected altitude/heading, baro rate, emergency, nav modes) | 1 |
| `path(hex)` | `GET /v1/flights/{hex}/path` | `list[TrackPoint]` sorted by time | 1 |

## Who calls what

| Job | Calls |
| --- | --- |
| listing | `fr24.summaries_by_operator` |
| snapshot | `wingbits.flights_batch` (route cells) |
| watch | `wingbits.flights_batch` (one box per watched flight) |
| confirmation (`app/pipeline/confirm.py`) | `fr24.summaries_by_ids`, `wingbits.flight`; `wingbits.path` once per alert |
| closure | `fr24.summaries_by_ids` (broken chains only) |

## Running

```bash
pip install -e ".[dev]"
scripts/check.sh        # lint + tests, no network
python -m app.check     # which sources the .env configures, limits and clocks; no network
docker compose build    # image for local and cloud
```
