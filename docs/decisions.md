# Decision log

Each decision has a code to cite in code, PRs and documents. The decisions of the previous
design (D1 to D25, 2026-11-28) are in the `main` branch history.

## 2026-11-29 · Lean baseline

| # | Decision | Choice |
| --- | --- | --- |
| B1 | Start over | Drop the previous collection design and code; keep it only in the `main` history |
| B2 | Positions | Free ADS-B: OpenSky and Wingbits; primary chosen after the coverage test |
| B3 | Planned destination | ~~adsb.lol routes first~~ superseded by B9 and B11 (adsb.lol client removed 2026-11-29) |
| B4 | Paid sources | FR24 and AeroAPI only for suspected flights, with daily/monthly caps |
| B5 | Budget | Up to US$ 20/month (unchanged) |
| B6 | Language | Repository, docs and interface in English; codes on screen in IATA (unchanged) |
| B7 | Automated checks | `scripts/check.sh` runs on GitHub Actions on every PR and push to `main` (free since the repository is public) |
| B8 | Wingbits role (first real run, 2026-11-29) | 150 nm per query and 12 requests/min: follows suspected flights (search, autopilot fields, path); OpenSky covers the map |
| B9 | Planned routes | Daily routes file (Virtual Radar Server standing data, 10,729 Vueling routes) looked up locally; FR24 summary for missing or implausible. The adsb.lol routeset API answered 201 with an empty body |
| B10 | One-off FR24 cap | `FR24_CAP_OVERRIDES` raises the cap for one UTC day only (2026-11-29: 7,300 after the old system's test spent 5,797) |
| B11 | Route check before any alert (2026-11-29, after 3 false alerts) | The routes file is a hint only. A suspect whose route came from it is checked with FR24 first (1 credit): same route → go on; other route → corrected, no alert; no answer → held, retried every 10 min. An AeroAPI destination without the `diverted` flag counts only on a checked route with the same origin. Normal flights are not checked (option B: cheap; the map marks their route "unverified") |
| B12 | ~~Positions in Brazil~~ (superseded by B14): OpenSky and Wingbits together, by region (2026-11-29) | OpenSky had no receiver south of Vacaria; Wingbits saw 80 aircraft OpenSky did not in the South/Southeast, and where both saw an aircraft they agreed (0.1 nm, <1 s, same altitude and callsign). Wingbits is asked by region (Sul, Sudeste, Centro-Oeste every 2 min in one request; Nordeste, Norte every 20 min), up to 80 boxes of 150 nm per request (100 refused), about 26,000 requests a month; intervals stretch on their own if the month runs ahead. Every cycle stores, per region, who saw what and how far apart (Coverage tab) |
| B13 | Coverage scope, worldwide, driven by the airlines (2026-11-29) | The world is split into cells the size of a Wingbits query (150 nm). Only cells where the monitored airlines fly are in scope: at least `SCOPE_MIN_ROUTES` (10) of their routes cross the cell, or at least `SCOPE_MIN_FLIGHTS_PER_DAY` (3) of their flights are seen there (7-day average). Adding an airline adds its cells (Qantas → Australia). Phase 1 records, for free, what OpenSky sees per cell (high and low) and where monitored aircraft vanish (lost) and come back (found). Phase 2 tests the suspicious cells with Wingbits; phase 3 sends Wingbits only to cells where it adds aircraft; phase 4 draws the map |
| B14 | Wingbits only where tests show it adds, worldwide (2026-11-29; replaces the fixed Brazil regions of B12) | Every cell in scope is tested with Wingbits against OpenSky's snapshot of the same cycle (80 cells per request). A test says `opensky_covers`, `wingbits_adds` (Wingbits sees a monitored aircraft, or at least 2 aircraft and 20% more, that OpenSky does not) or `unseen` (nobody sees anything and OpenSky saw nothing there in 24 h); an empty cell when OpenSky did see traffic that day says nothing. The status changes after 3 agreeing tests. Cells `wingbits_adds` are collected every 2 min (80 most used first) and each answer re-tests them; the others are re-tested every 24 h, unknown ones every 10 min; probing runs every 2 min while cells are unknown, 10 min after. ~720 + ~144 requests a day; intervals stretch if the month runs ahead. Coverage tab: world map of the cells |
| B15 | Daily crosscheck against FR24 (2026-11-29) | Once a day after 03:00 UTC (`crosscheck` service) every flight the airline operated the previous UTC day is read from FR24 flight summary (15-minute windows, 2 credits per ended flight, at most `CROSSCHECK_MAX_CREDITS`). FR24 is the reference: diverted, returned or normal. Each flight is set next to our alert: detected (with minutes before landing), late, missed, false alarm or ok, plus how much of its airborne time OpenSky/Wingbits saw. Crosscheck tab. This is the real-life backtest |
| B16 | Keys in the macOS Keychain, one `.env` (2026-11-29) | API keys live in the Keychain (service `gfdm`, `scripts/keys.sh`); `scripts/start.sh` passes them to the containers. The project folder has one `.env` with settings only; start.sh refuses to start if a key is written in it. No `.env.example`: settings are listed in docs/configuration.md |
| B17 | Vueling only (2026-11-29) | `MONITORED_AIRLINES=VLG`. Free ADS-B coverage in Brazil and Kazakhstan was measured too weak (AZU2624, QAZ351 never received); the code stays airline-agnostic, the scope is Vueling until the crosscheck proves the cycle |
| B18 | Run on AWS (2026-11-29) | One EC2 `t4g.small` (Ubuntu 24.04, ARM) in `us-east-2` (the Free plan locks the account to its project's region) runs the same `docker-compose.yml` 24/7, plus `deploy/aws/compose.yml` (Caddy: HTTPS from Let's Encrypt on `<ip>.sslip.io` and one password in front of the dashboard; web stays on 127.0.0.1). Keys in Parameter Store `/gfdm/*` (SecureString), read at start by the IAM role `gfdm-ec2`, which can read only that path; no SSH, shell through Session Manager; security group opens only 80/443. A systemd unit runs `scripts/cloud-start.sh` (pull main, keys, up) at every boot. ~US$ 17.50/month, covered by the new-account Free Tier credits; without them it plus AeroAPI goes past B5. The Mac stack is stopped while the cloud runs (shared API quotas). `CROSSCHECK_FIRST_DAY` skips the first, partly watched day. Guide: docs/cloud-aws.md |

## Kept from the previous design

- Always tell a possible (inferred) diversion apart from a confirmed one.
- Alert states: Possible → Confirmed → Landed → Closed (30 min after landing, or 3 h without data).
- Personal use, running locally first.
