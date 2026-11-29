# Decision log

Each decision has a code to cite in code, PRs and documents. The decisions of the previous
design (D1 to D25, 2026-11-28) are in the `main` branch history.

## 2026-11-29 · Lean baseline

| # | Decision | Choice |
| --- | --- | --- |
| B1 | Start over | Drop the previous collection design and code; keep it only in the `main` history |
| B2 | Positions | Free ADS-B: OpenSky and Wingbits; primary chosen after the coverage test |
| B3 | Planned destination | adsb.lol routes first, FR24 flight summary light when missing |
| B4 | Paid sources | FR24 and AeroAPI only for suspected flights, with daily/monthly caps |
| B5 | Budget | Up to US$ 20/month (unchanged) |
| B6 | Language | Repository, docs and interface in English; codes on screen in IATA (unchanged) |
| B7 | Automated checks | `scripts/check.sh` runs on GitHub Actions on every PR and push to `main` (free since the repository is public) |
| B8 | Wingbits role (first real run, 2026-11-29) | 150 nm per query and 12 requests/min: follows suspected flights (search, autopilot fields, path); OpenSky covers the map |
| B9 | Planned routes | Daily routes file (Virtual Radar Server standing data, 10,729 Vueling routes) looked up locally; FR24 summary for missing or implausible. The adsb.lol routeset API answered 201 with an empty body |
| B10 | One-off FR24 cap | `FR24_CAP_OVERRIDES` raises the cap for one UTC day only (2026-11-29: 7,300 after the old system's test spent 5,797) |
| B11 | Route check before any alert (2026-11-29, after 3 false alerts) | The routes file is a hint only. A suspect whose route came from it is checked with FR24 first (1 credit): same route → go on; other route → corrected, no alert; no answer → held, retried every 10 min. An AeroAPI destination without the `diverted` flag counts only on a checked route with the same origin. Normal flights are not checked (option B: cheap; the map marks their route "unverified") |
| B12 | Positions in Brazil: OpenSky and Wingbits together, by region (2026-11-29) | OpenSky had no receiver south of Vacaria; Wingbits saw 80 aircraft OpenSky did not in the South/Southeast, and where both saw an aircraft they agreed (0.1 nm, <1 s, same altitude and callsign). Wingbits is asked by region (Sul, Sudeste, Centro-Oeste every 2 min in one request; Nordeste, Norte every 20 min), up to 80 boxes of 150 nm per request (100 refused), about 26,000 requests a month; intervals stretch on their own if the month runs ahead. Every cycle stores, per region, who saw what and how far apart (Coverage tab) |

## Kept from the previous design

- Always tell a possible (inferred) diversion apart from a confirmed one.
- Alert states: Possible → Confirmed → Landed → Closed (30 min after landing, or 3 h without data).
- Personal use, running locally first.
