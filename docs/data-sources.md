# Data sources

Checked on 2026-11-29. Only ADS-B sources give positions, and ADS-B never carries origin or
destination, so routes and the diversion signal come from other sources.

| Source | Gives | Cost and limits | Diversion signal |
| --- | --- | --- | --- |
| OpenSky Network | live positions of every aircraft (`/states/all`) | free; 4,000 credits/day; whole world = 4 credits per call | no |
| Wingbits Customer API | live positions by area (batch of areas in one call), search by callsign or IATA flight number, flight path, aircraft details incl. selected altitude/heading and emergency status | participant Starter plan: 30,000 requests/month, free for station owners | no |
| Routes file (VRS standing data) | planned route per callsign (10,729 Vueling routes) | free public file, downloaded once a day | no |
| adsb.lol | live positions (its routeset API answered empty on 2026-11-29: not used) | free; 500 requests/day without a key | no |
| Flightradar24 API (Explorer) | flight summary: origin, planned destination, actual destination, takeoff and landing | US$ 9/month, 60,000 credits; 10 requests/min; 20 results per response; summary light = 1 credit per live flight | indirect: `dest_icao_actual` differs from `dest_icao` |
| FlightAware AeroAPI (Personal) | flight status incl. `diverted` | US$ 5 free/month; `/flights/{ident}` US$ 0.005; 10 result sets/min; no alerts on this tier | yes, but not always reliable |

## Not used

- Flightradar24 live positions and tracks: 6 to 40 credits per flight, does not fit the plan.
- AeroAPI push alerts: need the Standard tier (US$ 100/month minimum).
- EUROCONTROL NM B2B: only for eligible organizations.

## Docs

- Wingbits: https://customer-api.wingbits.com/docs
- OpenSky: https://openskynetwork.github.io/opensky-api/rest.html
- adsb.lol: https://api.adsb.lol/docs
- Flightradar24: https://fr24api.flightradar24.com/docs
- AeroAPI: https://www.flightaware.com/aeroapi/portal
