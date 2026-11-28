# Implementation roadmap

The local MVP packages, each with a flowchart, are in [scopes.md](scopes.md).

Order set in the master file: internal contracts, simulator and tests before any real
provider integration. Each step becomes one or more small pull requests.

1. **Repository skeleton**: folder layout, configuration, Docker Compose (api, worker,
   dashboard, db), lint and tests, `/health`. *(done)*
2. **Canonical model and schema**: Pydantic entities (Flight, FlightSnapshot, FlightPosition,
   Airport, FlightEvent, Alert, Provider, IngestionRun), SQLAlchemy models and the first
   Alembic migration ([Document 05](05-database-design.md)). *(done)*
3. **Simulator adapter**: provider interface and a simulator with test trajectories: normal
   route, holding, approach to an alternate, return to origin and change of candidate airport.
   *(done, see [simulator.md](simulator.md))*
4. **Detection engine**: possible/confirmed diversion rules with evidence and confidence;
   configurable thresholds (final values depend on real data).
   *(done, see [03-detection-rules.md](03-detection-rules.md))*
5. **Idempotent alert cycle**: occurrence key, state promotion without duplicates, closing
   30 min after the actual landing time, recovery after a restart. *(done, `app/alerts/cycle.py`)*
6. **API**: `/summary`, `/alerts` (active and history, with filters) and `/alerts/{id}`. *(done)*
7. **Dashboard**: active alerts, detail with track and timeline, history. *(done)*
8. **Real provider**: first the Flightradar24 Explorer adapter (main source, done), then
   AeroAPI Personal (cross-check), per D1. Wingbits comes later.
9. **AWS**: deployment (Document 09).

## Open questions

Explicit diversion status from the provider, detection thresholds, the 15-min interval in the
contract, retention, source of the actual landing time, identity key/codeshare and SLA
targets. Do not code any assumption about these as fact.
