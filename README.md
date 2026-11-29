# Global Flight Disruption Monitor

Monitors Vueling flights and flags when an aircraft stops heading to its planned destination
(a diversion to another airport or a return to origin), then checks every day against
Flightradar24 whether it caught them and how early.

> **Core principle:** always tell a *possible* (inferred) diversion apart from a *confirmed*
> one. An inferred airport is always shown as "estimated", never as fact.

**Starting a new session (person or AI)?** Read [CLAUDE.md](CLAUDE.md) first: state, rules,
and where everything is.

## How it works

```mermaid
flowchart LR
    A[Positions every 2 min<br/>OpenSky + Wingbits, free] --> B[Route of each flight<br/>routes file, checked with FR24]
    B --> C[Detect<br/>trajectory, squawk, landing elsewhere]
    C --> D[Confirm suspects<br/>FR24 + AeroAPI]
    D --> E[Alert and dashboard]
    E --> F[Next day: crosscheck vs FR24<br/>detected? how early?]
```

Full flow, data sources per piece of information and cost: [docs/architecture.md](docs/architecture.md).

## Run it

Docker Desktop open, then:

```bash
scripts/keys.sh            # the API keys stored in the macOS Keychain (never in a file)
scripts/start.sh           # database, cycle, crosscheck and dashboard; opens localhost:8000
scripts/logs.sh            # follow the cycle
scripts/stop.sh            # stop (data is kept)
```

Settings are in one `.env` file (no keys in it); every setting and how keys work:
[docs/configuration.md](docs/configuration.md). Details: [docs/running.md](docs/running.md).

Dashboard tabs: **Live** (map and alerts), **History**, **Coverage** (world map of where the
free sources see Vueling), **Crosscheck** (each day vs FR24).

## Docs

- [CLAUDE.md](CLAUDE.md): state of the project and rules for any session
- [Architecture and flowchart](docs/architecture.md)
- [Configuration and keys](docs/configuration.md)
- [Data sources](docs/data-sources.md)
- [API clients](docs/api-clients.md)
- [Detection rules](docs/detection.md)
- [Database](docs/database.md)
- [Running](docs/running.md)
- [Decisions B1–B17](docs/decisions.md)

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
scripts/check.sh    # lint + tests; no test calls a real API (also on GitHub for every PR)
```
