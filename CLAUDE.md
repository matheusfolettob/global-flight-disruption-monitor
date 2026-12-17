# CLAUDE.md: read this first

Context for any AI session (or person) working on this repository. Owner: Matheus.

## Rules

1. **Never read, print or copy secrets.** Do not open `.env`, `.env.*`, the Keychain, or run
   commands that show environment variables of the containers (`env`, `printenv`,
   `docker compose config`, `docker inspect`, `docker compose exec ... env`). Keys live in the
   macOS Keychain (`scripts/keys.sh`); `.env` holds settings only. To know which keys exist:
   `scripts/keys.sh` (prints names, never values).
2. **No paid or quota API call without Matheus's explicit OK** in the conversation, including
   test calls (FR24 credits, Wingbits requests). Say what the call costs first. Diagnostics
   read the logs and the database (`runs`, `positions`, `watches`), not the APIs.
3. **Build in GitHub, not on his computer.** Branch → PR → he merges → `git pull` →
   `scripts/start.sh`. Commit and PR text in English; talk to him in Brazilian Portuguese,
   plain and direct; he is visual (diagrams, tables, screenshots).
4. **Measure before building on a data source.** On 2026-11-29 a lot was built on free ADS-B
   coverage that turned out not to exist in Brazil and Kazakhstan. Test coverage first.
5. Keep the folder clean: no new config files, no diagnostic files in the repo (`runs/` is
   ignored), no half-used sources. Every decision goes in `docs/decisions.md`.

## State (2026-12-01)

- **Scope: Vueling only** (`MONITORED_AIRLINES=VLG`), Europe.
- **Sources: FR24 and Wingbits only** (B19–B22). OpenSky, the routes file, the coverage cells
  and AeroAPI were removed; their code is in the branch `archive/v1-opensky-2026-11-29`.
  AeroAPI comes back in a later stage (B22).
- **One worker** (`app/worker.py`, service `worker`) runs four jobs ([architecture](docs/architecture.md)):
  - **listing** every 30 min: FR24 flight summary light, `operating_as=VLG`, flights first seen
    since the last listing; each flight paid once (B19);
  - **snapshot** every 15 min: Wingbits, the 150 nm cells crossed by the routes of flights that
    may be in the air; clues put flights on the watch (B20);
  - **watch** every 2 min: Wingbits, one box per watched flight, one request; the detection
    engine; confirmation with FR24 by id + Wingbits autopilot (B20, B22);
  - **closure** daily after 10:00 UTC: settles yesterday by chaining each aircraft's flights,
    FR24 only where the chain breaks; detected / late / missed / false alarm (B21).
- **Dashboard** (`app/web/`, D3 map, dark theme): Live, History (alerts + watches), Coverage
  (per route), Crosscheck (the daily closure).
- **Report** (B28): `app/report.py`, one Markdown file from the database only (jobs, spend,
  list, coverage, landing check, clue precision, closure accuracy, every disruption and alert,
  errors). Dashboard button ↓ or `/api/report?days=7`; shell `scripts/report.sh [days]`.
  **To review the system, ask Matheus for this file first.**
- **Alert e-mails** (B29): `app/notify.py`, Amazon SES; possible, holding and confirmed, once
  each per alert, with a Flightradar24 link. Setup and test: `docs/cloud-aws.md`, 'Alert e-mails'.
- **Running on AWS since 2026-12-01 22:27 UTC.** First listing: 56 flights; first snapshot:
  19 of 21 expected airborne seen, 0 unlisted. B25 fixed the listing's empty-window bug.
- **Database**: fresh schema, migrations 0001–0002, Docker volume `pipeline` (B23). The OpenSky-era
  volume `data` is untouched.
- **AWS** (B18, `docs/cloud-aws.md`): same compose on one EC2 `t4g.small`, keys in Parameter
  Store `/gfdm/*`, Caddy with HTTPS and a password. FR24 and Wingbits answer from there. Only
  one place runs at a time: the Mac or AWS.
- **Budget** (estimates, check `runs.spent` after the first days):
  - FR24 Explorer: 60,000 credits a month, daily cap 1,900; expected ~1,300–1,450 a day while
    the landing check runs in `all` (calibration, B26), ~850 without it.
  - Wingbits: 30,000 requests a month; expected ~470 a day; the watch slows down if the
    month runs ahead.

## Open questions

- First real days: Wingbits coverage of the FR24 list (Coverage tab), `unlisted` counts, cost
  per job, how many flights the chain settles for free, clues that were noise.
- Next: a daily EUROCONTROL count per operator as a double-check of the list (find a
  machine-readable source first), then METAR (phase 2, B24).

## Where things are

`app/sources` (FR24 and Wingbits clients, HTTP, budget), `app/pipeline` (listing, snapshot,
watch, closure, confirm, assess, expected, coverage, grid), `app/detection` (clues, engine),
`app/storage` (tables, repo, airports), `app/worker.py`, `app/web`, `migrations/` (0001–0002),
`app/report.py`, `tests/` (no real API; `test_pipeline.py` runs the four jobs end to end),
`scripts/` (start, stop, logs, keys, check, cloud-start, report), `deploy/aws/`, `docs/`.
