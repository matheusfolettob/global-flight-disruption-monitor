# Global Flight Disruption Monitor

Monitors Vueling flights and flags when an aircraft stops heading to its planned destination
(a diversion to another airport or a return to origin), then settles every flight the next
day to measure whether it caught them and how early.

> **Core principle:** always tell a *possible* (inferred) diversion apart from a *confirmed*
> one. An inferred airport is always shown as "estimated", never as fact.

**Starting a new session (person or AI)?** Read [CLAUDE.md](CLAUDE.md) first: state, rules,
and where everything is.

## How it works

```mermaid
flowchart LR
    A[Flight list every 30 min<br/>FR24] --> B[Snapshot every 15 min<br/>Wingbits]
    B --> C[Clue?<br/>receding, off track, low,<br/>holding, emergency]
    C --> D[Watch every 2 min<br/>Wingbits + detection]
    D --> E[Confirm<br/>FR24 + Wingbits]
    E --> F[Alert and dashboard]
    F --> G[Next day: closure<br/>chain each aircraft's flights]
```

Full flow, data sources per piece of information and cost: [docs/architecture.md](docs/architecture.md).

## Run it

Docker Desktop open, then:

```bash
scripts/keys.sh            # the API keys stored in the macOS Keychain (never in a file)
scripts/start.sh           # database, worker and dashboard; opens localhost:8000
scripts/logs.sh            # follow the worker
scripts/stop.sh            # stop (data is kept)
```

Settings are in one `.env` file (no keys in it); every setting and how keys work:
[docs/configuration.md](docs/configuration.md). Details: [docs/running.md](docs/running.md).

Dashboard tabs: **Live** (map, watched flights and alerts), **History** (alerts and watches),
**Coverage** (how much of each route Wingbits sees), **Crosscheck** (each day closed: what
happened vs what we caught).

## Docs

- [CLAUDE.md](CLAUDE.md): state of the project and rules for any session
- [Architecture and flowchart](docs/architecture.md)
- [Configuration and keys](docs/configuration.md)
- [Data sources](docs/data-sources.md)
- [API clients](docs/api-clients.md)
- [Detection rules](docs/detection.md)
- [Database](docs/database.md)
- [Running](docs/running.md)
- [Decisions B1–B24](docs/decisions.md)
- [AWS](docs/cloud-aws.md)

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
scripts/check.sh    # lint + tests; no test calls a real API (also on GitHub for every PR)
```
