# Data sources

Checked on 2026-11-29 and 2026-12-01. ADS-B never carries origin or destination, so the route
comes from FR24 and only the position from Wingbits.

| Source | Gives | Cost and limits | Used for |
| --- | --- | --- | --- |
| Flightradar24 API (Explorer) | flight summary light: flight number, callsign, registration, hex, type, origin, planned and actual destination, first seen, takeoff, landing | US$ 9/month, 60,000 credits; 10 requests/min; 20 results per response; 1 credit per live flight, 2 per ended flight, 1 per empty answer | the list of flights (B19), confirmation, closure (B21) |
| Wingbits Customer API | live positions in up to 80 boxes of 150 nm per request; one aircraft with autopilot selections and emergency status; track | participant Starter plan: 30,000 requests/month, 12/min, free for station owners | snapshot and watch (B20), confirmation |

## Not used

- OpenSky: blocks AWS and other big clouds (2026-11-29: no answer in 20 s from EC2) and
  missed flights. Client in the archive branch.
- Routes file (VRS standing data): Vueling reuses callsigns; wrong routes. FR24 replaces it.
- FlightAware AeroAPI: left for a later stage (B22); `diverted` flag not always reliable.
- Flightradar24 live positions (6–8 credits per flight) and tracks (40): do not fit the plan.
- EUROCONTROL NM B2B and DDR2: only for eligible organizations (B24).

## Docs

- Flightradar24: https://fr24api.flightradar24.com/docs
- Wingbits: https://customer-api.wingbits.com/docs

## Learned

- FR24's `dest_icao_actual` is often filled only at landing (QAZ351 on 2026-11-29); sometimes
  earlier (VY3001). Good for confirmation and the closure, not for catching a return live.
- Wingbits: a batch of areas counts as one request; 80 boxes accepted, 100 refused; 150 nm per
  box on the participant plan.
- Coverage: Europe is well received; Brazil and Kazakhstan are not (why scope is Vueling).
