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

## Kept from the previous design

- Always tell a possible (inferred) diversion apart from a confirmed one.
- Alert states: Possible → Confirmed → Landed → Closed (30 min after landing, or 3 h without data).
- Personal use, running locally first.
