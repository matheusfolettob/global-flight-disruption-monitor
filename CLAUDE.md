# CLAUDE.md: read this first

Context for any AI session (or person) working on this repository. Owner: Matheus.

## Rules

1. **Never read, print or copy secrets.** Do not open `.env`, `.env.*`, the Keychain, or run
   commands that show environment variables of the containers (`env`, `printenv`,
   `docker compose config`, `docker inspect`, `docker compose exec ... env`). Keys live in the
   macOS Keychain (`scripts/keys.sh`); `.env` holds settings only. To know which keys exist:
   `scripts/keys.sh` (prints names, never values).
2. **No paid or quota API call without Matheus's explicit OK** in the conversation, including
   test calls (FR24 credits, AeroAPI dollars, Wingbits requests, OpenSky credits). Say what the
   call costs first. Diagnostics read the logs and the database, not the APIs.
3. **Build in GitHub, not on his computer.** Branch → PR → he merges → `git pull` →
   `scripts/start.sh`. Commit and PR text in English; talk to him in Brazilian Portuguese,
   plain and direct; he is visual (diagrams, tables, screenshots).
4. **Measure before building on a data source.** On 2026-11-29 a lot was built on free ADS-B
   coverage that turned out not to exist in Brazil and Kazakhstan. Test coverage first.
5. Keep the folder clean: no new config files, no diagnostic files in the repo (`runs/` is
   ignored), no half-used sources. Every decision goes in `docs/decisions.md`.

## State (2026-11-29)

- **Scope: Vueling only** (`MONITORED_AIRLINES=VLG`), decision B17.
- **Cycle every 2 min** (`app/cycle.py`, service `worker`):
  - positions from OpenSky, whole world;
  - Wingbits only in the cells where tests showed it adds aircraft (B14);
  - routes from the routes file, a hint only, checked with FR24 before any alert (B11);
  - detection (`app/detection/`);
  - confirmation of suspects with FR24 + AeroAPI.
- **Coverage** (B13, B14, `app/coverage/`): the world in 150 nm cells. Only cells where Vueling
  flies are in scope. Each one is tested with Wingbits against OpenSky, and its status (OpenSky
  covers / Wingbits adds / nobody sees) changes after 3 agreeing tests.
- **Daily crosscheck** (B15, `app/crosscheck.py`, service `crosscheck`): after 03:00 UTC it
  reads every Vueling flight of the previous UTC day from FR24 and records, per flight:
  - FR24's verdict: diverted, returned or normal;
  - our outcome: detected (minutes before landing), late, missed, false alarm or ok;
  - how much of the flight our free sources saw.

  This is the real-life backtest Matheus wants: the motor runs, and each morning the
  Crosscheck tab says what it caught and how early. Manual run, which asks before spending:
  `docker compose exec crosscheck python -m app.crosscheck --day YYYY-MM-DD`.
- **Dashboard** (`app/web/`, D3 map, dark theme): Live, History, Coverage, Crosscheck.
- **AWS** (B18, `docs/cloud-aws.md`): the same compose on one EC2 `t4g.small`, keys in
  Parameter Store `/gfdm/*`, Caddy with HTTPS and a password in front of the dashboard
  (`deploy/aws/`, `scripts/cloud-start.sh`). Only one place runs at a time: the Mac or AWS
  (they share the API quotas). Matheus does the console steps; never handle key values.
- **Budget:**
  - FR24 Explorer: 60,000 credits a month, daily cap `FR24_DAILY_CREDIT_CAP`=1900; the
    crosscheck uses ~1,400 a day.
  - Wingbits: 30,000 requests a month, ~26,000 used by the coverage cells.
  - OpenSky: 4,000 credits a day, 4 per cycle.
  - AeroAPI: US$ 4.50 a month.

## Open questions

- The first crosscheck results (first run: the night after this was merged). Look at missed
  and late flights, and at coverage per flight, before changing detection rules.
- FR24 cost per crosscheck run: compare the stored `credits` with the ~1,400 estimate.

## Where things are

`app/sources` (one client per API), `app/flows` (positions, routes, route check,
confirmation), `app/detection`, `app/coverage`, `app/crosscheck.py`, `app/cycle.py`,
`app/storage` (tables, repo), `app/web`, `migrations/` (0001–0008), `tests/` (no real API),
`scripts/` (start, stop, logs, keys, check, cloud-start), `deploy/aws/` (EC2 setup), `docs/`.
