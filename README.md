# Global Flight Disruption Monitor

Monitors airline flights and flags when an aircraft stops heading to its planned destination
(a diversion to another airport or a return to origin).

> **Core principle:** always tell a *possible* (inferred) diversion apart from a *confirmed*
> one. An inferred airport is always shown as "estimated", never as fact.

## Status

Restarting from a lean baseline (2026-11-29). The previous design is in the `main` history.

## How it works

Free ADS-B positions every 2 minutes, the route of each flight looked up once, diversion rules
on every new position, and paid sources only to confirm suspected flights.

```mermaid
flowchart LR
    A[Positions<br/>OpenSky + Wingbits] --> B[Identify flight<br/>route lookup]
    B --> C[Detect]
    C --> D[Confirm suspects<br/>FR24 + AeroAPI]
    D --> E[Alert and dashboard]
```

Full flow, steps, data and cost: [docs/architecture.md](docs/architecture.md).

## Docs

- [Architecture and flowchart](docs/architecture.md)
- [Data sources](docs/data-sources.md)
- [Decisions](docs/decisions.md)

## Configuration

Copy `.env.example` to `.env` and fill in the keys. `.env` never goes to Git.
`RUN_MODE=simulator` runs the test scenarios without any key.
