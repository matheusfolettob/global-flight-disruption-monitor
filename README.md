# Global Flight Disruption Monitor

Monitors flights and flags when an aircraft stops heading to its planned destination (a
diversion to an alternate airport or a return to origin). It turns data from external
providers into normalized events and operational alerts on a dashboard.

> **Core principle:** always tell a *possible/inferred* diversion apart from a *confirmed*
> one. An inferred alternate airport is always shown as "estimated", never as fact.

## MVP scope

- Personal use, running locally; budget up to US$ 20/month ([decisions](docs/decisions.md)).
- Periodic ingestion (every 15 min) from a provider or from the simulator.
- Normalization into an internal canonical model, independent of any vendor.
- Detection of possible and confirmed diversions, with evidence and a confidence level.
- One alert per occurrence, updated idempotently:
  **Possible → Confirmed → Landed → Closed** (30 min after the actual landing time).
- Events and their history are stored; the dashboard shows active alerts and history.

Full details in [`docs/`](docs/README.md). Decisions made so far: [`docs/decisions.md`](docs/decisions.md).

## Stack

| Layer | Technology |
| --- | --- |
| Backend/API | Python 3.12 + FastAPI |
| Interface | Static HTML/JS served by FastAPI |
| Database | PostgreSQL + SQLAlchemy + Alembic |
| Validation | Pydantic |
| HTTP | HTTPX |
| Scheduling | APScheduler |
| Local environment | Docker + Docker Compose |
| Tests | Pytest (+ Ruff for lint) |

Architecture: a modular monolith in containers, able to move to AWS later (EC2, RDS, S3,
CloudWatch, Secrets Manager) without rewriting the core logic.

## Layout

```
app/
├── api/           # FastAPI and routes
├── core/          # configuration, logging and utilities
├── domain/        # canonical model and domain rules
├── providers/     # provider adapters and the simulator
├── ingestion/     # collection and scheduling (worker)
├── detection/     # diversion rules and inference
├── alerts/        # alert lifecycle and idempotency
├── repositories/  # persistence
└── web/           # dashboard (HTML, CSS, JS)
migrations/        # Alembic
tests/             # Pytest
docs/              # project documentation
scripts/           # utilities
```

## How to run

### On a Mac, with one command

With Docker Desktop open:

```bash
scripts/start.sh   # starts the database, worker, API and dashboard
scripts/stop.sh    # stops everything; data is kept
```

- Dashboard: http://localhost:8000
- API: http://localhost:8000/health (interactive docs at `/docs`)

Step by step in [docs/running-locally.md](docs/running-locally.md).

### Locally (without Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.api.main:app --reload
```

### Database and migrations

```bash
alembic upgrade head   # uses DATABASE_URL
```

In Docker Compose, the `migrate` service applies the migrations and loads the airports on
every start.

### Tests and lint

The project runs without GitHub Actions ([D6](docs/decisions.md)). Before opening a PR:

```bash
scripts/check.sh
```

The script runs `ruff check`, `ruff format --check` and `pytest`. The schema tests need a
disposable database in `TEST_DATABASE_URL`; without it they are skipped (the script says so).

## Status

Being built in small steps. See the [roadmap](docs/roadmap.md) and the [scopes](docs/scopes.md).

Data providers (D1): Flightradar24 Explorer is the main source, and AeroAPI Personal is used to
cross-check. The simulator runs everything without credentials; no external API capability is
assumed.
