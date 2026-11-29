# API clients

One module per source in `app/sources/`, all returning the models in `app/sources/models.py`
(feet, knots, ft/min, UTC). Flows that combine them are in `app/flows/`. No test calls a real
API: every test uses recorded responses (`tests/conftest.py`).

## Common behaviour

| Concern | How |
| --- | --- |
| Errors | `AuthError` (401/403), `QuotaExceeded` (402/429, or our own budget), `Unavailable` (timeout, network, 5xx), `BadRequest` (other 4xx). All are `SourceError`. |
| Budget | `Budget` holds one bucket per source (day or month). A client calls `check` before a paid call and `charge` after; `usage()` syncs with the source's own count. |
| Rate limits | `RateLimiter` waits inside the one-minute window: FR24 10/min, AeroAPI 10/min, Wingbits from `/v1/account/usage`. |
| Config | Only environment variables (`app/config.py`), so the same image runs locally and in the cloud. |

## OpenSky — `app/sources/opensky.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `states(bbox=None)` | `GET /api/states/all` [lamin, lomin, lamax, lomax], Bearer token | `list[AircraftState]` | 1–4 credits by area; world = 4 |
| `airline_states(airlines, bbox)` | same, filtered by callsign prefix | `list[AircraftState]` | same |
| `usage()` | none (from the `X-Rate-Limit-Remaining` header) | `SourceUsage` | free |

Token: `POST auth.opensky-network.org/.../token` (client credentials), reused for 28 min,
renewed once on a 401. Units converted from metres and m/s.

## Wingbits — `app/sources/wingbits.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `usage()` | `GET /v1/account/usage` | plan, per-minute limit, quota, `max_area_nm` | free |
| `flights_box(la, lo, w, h)` | `GET /v1/flights?by=box&unit=nm` | `list[AircraftState]` | 1 request |
| `flights_radius(la, lo, rad)` | `GET /v1/flights?by=radius&unit=nm` | `list[AircraftState]` | 1 request |
| `flights_batch(areas)` | `POST /v1/flights` [{alias, by, la, lo, w, h, unit}] | `{alias: states}` | charged 1 per area until confirmed |
| `flights_in(bbox)` / `airline_states` | batch over `split_area(bbox, max_area_nm)`, one entry per hex | `list[AircraftState]` | as above |
| `search(query)` | `GET /v1/flights/search?query=` (callsign, hex, registration, VY1234) | `AircraftState` or None | 1 request |
| `flight(icao24)` | `GET /v1/flights/{icao24}` | state + `AutopilotState` (selected altitude/heading, baro rate, emergency, nav modes) | 1 request |
| `path(icao24)` | `GET /v1/flights/{icao24}/path` | `list[TrackPoint]` sorted by time | 1 request |
| `details(icao24)` / `details_batch(list)` | `GET /v1/flights/details/{icao24}` / `POST /v1/flights/details` (≤100) | `AircraftDetails` | 1 request |

To confirm on the first live call: batch counting, and whether `{id}` is the hex.

## adsb.lol — `app/sources/adsblol.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `routes([(callsign, lat, lon)])` | `POST /api/0/routeset` {"planes": [...]}, 100 per call | `{callsign: Route}` (origin, destination, stops, flight number, plausible) | free |
| `by_callsign(callsign)` | `GET /v2/callsign/{callsign}` | `list[AircraftState]` | 1 of 500/day |
| `around(lat, lon, radius_nm)` | `GET /v2/point/{lat}/{lon}/{radius}` | `list[AircraftState]` | 1 of 500/day |

The routeset response is not in the OpenAPI document; the fields read are the ones the
adsb.lol map uses. To confirm on the first live call.

## Flightradar24 — `app/sources/fr24.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `summaries_by_ids(ids)` | `GET /api/flight-summary/light?flight_ids=` (15 per call) | `list[FlightSummary]` | 1 per live flight, 2 per ended, 1 if empty |
| `summaries_by_callsigns(cs, since, until)` | `...?callsigns=&flight_datetime_from=&flight_datetime_to=` (default last 12 h) | `list[FlightSummary]` | same |
| `summaries_by_flights(flights, ...)` | `...?flights=VY1234` | `list[FlightSummary]` | same |
| `latest_by_callsign(cs)` | by callsigns, newest `first_seen` | `FlightSummary` or None | same |
| `usage(period)` | `GET /api/usage?period=24h` | credits by endpoint | free |

`FlightSummary.diverted_to` is the actual destination when it differs from the planned one.

## AeroAPI — `app/sources/aeroapi.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `flights(ident, start, end)` | `GET /flights/{ident}?ident_type=designator&max_pages=1` | `list[AeroFlight]` (diverted, cancelled, status, origin, destination) | US$ 0.005 |
| `current_flight(ident)` | same, latest departed | `AeroFlight` or None | US$ 0.005 |
| `track(fa_flight_id)` | `GET /flights/{id}/track` | `list[TrackPoint]` (altitude ×100 ft) | US$ 0.012 |
| `usage()` | `GET /account/usage` | total cost | free |

## Flows — `app/flows/`

| Flow | Input | Calls | Output |
| --- | --- | --- | --- |
| `positions.collect(airlines, fetchers)` | airline ICAO codes | primary source, backup if it fails | `PositionsResult` (source used, states, errors) |
| `routes.identify(states, adsblol, fr24, known)` | latest state per callsign | adsb.lol routeset; FR24 for missing or implausible | `RoutesResult` (routes, missing, errors) |
| `confirmation.confirm(suspect, fr24, aeroapi, wingbits)` | callsign, planned destination, hex, flight number | FR24 summary, AeroAPI flight, Wingbits autopilot + path | `ConfirmationResult` (signals, provider_confirms, confirmed_airport) |

A failing or exhausted source is recorded in `errors` and the flow carries on.

## Running

```bash
pip install -e ".[dev]"
scripts/check.sh        # lint + tests, no network
python -m app.check     # which sources the .env configures; no network
docker compose build    # image for local and cloud
```

## Route book — `app/sources/routebook.py`

| Method | Request | Returns | Cost |
| --- | --- | --- | --- |
| `download(url)` | `GET routes.csv.gz` (public file, once a day) | file text | free |
| `parse(text, airlines)` | local | `{callsign: RouteRow}` for the monitored airlines | free |
| `RouteBook.lookup(callsign, lat, lon)` | local | `Route` on the leg the aircraft is on, `plausible` when within 150 nm of extra distance | free |
| `RouteBook.routes([(callsign, lat, lon)])` | local | `{callsign: Route}` (same shape the flow uses) | free |

Stored in the `routes` table by `python -m app.storage.routes` (docker-compose runs it on
start). The adsb.lol `routeset` method stays in the client but is not used: on 2026-11-29 it
answered 201 with an empty body, also to a plain `curl`.
