# 05 · Database Design & Data Modeling

> Initial version, implemented in `app/domain/` (canonical model) and `app/repositories/models.py`
> (tables), with the migration `migrations/versions/20261128_0001_schema_inicial.py`.

## Product view

The database stores three different things, and the design keeps them apart:

1. **What the provider said** (snapshots and positions): never overwritten or mixed with
   inferences.
2. **What the system concluded** (events, evidence, confidence): always with the source of the
   conclusion (`observed` or `inferred`) and the reason.
3. **What the dashboard shows** (alerts): one per occurrence, with the time it leaves the active
   list computed from the actual landing.

Key guarantees live in the database itself, not only in the code: a flight cannot have two
active events at once, an event cannot have two alerts, and a candidate airport cannot be stored
without saying whether the provider reported it or it was inferred.

## Diagram

```mermaid
erDiagram
    providers ||--o{ flight_external_ids : ""
    providers ||--o{ ingestion_runs : ""
    providers ||--o{ provider_raw_records : ""
    providers ||--o{ flight_snapshots : ""
    providers ||--o{ flight_positions : ""
    airports ||--o{ flights : "origin / planned destination"
    flights ||--o{ flight_external_ids : ""
    flights ||--o{ flight_snapshots : ""
    flights ||--o{ flight_positions : ""
    flights ||--o{ flight_events : "occurrences"
    ingestion_runs ||--o{ flight_snapshots : ""
    ingestion_runs ||--o{ provider_raw_records : ""
    provider_raw_records ||--o{ flight_snapshots : ""
    flight_snapshots ||--o{ flight_positions : ""
    flights ||--o{ flight_plans : ""
    providers ||--o{ flight_plans : ""
    flight_events ||--o{ event_evidence : ""
    flight_events ||--o{ event_state_changes : "history"
    flight_events ||--o| alerts : "one alert"
    airports ||--o{ flight_events : "candidate / actual landing"
```

## Tables

| Table | Purpose | Main keys and constraints |
| --- | --- | --- |
| `providers` | Data vendors (including `simulator`). | `code` unique |
| `airports` | Airport list (ICAO, IATA, coordinates, time zone). | `icao_code` unique; CHECK on latitude/longitude |
| `flights` | Internal flight identity. | Unique on (`airline_code`, `flight_number`, `operational_date`, `origin_airport_id`) |
| `flight_external_ids` | The flight's IDs at each provider; a flight can have several. | Unique on (`provider_id`, `external_id`) |
| `ingestion_runs` | Each collection run: start/end, status, counts, errors. | Index on `started_at` |
| `provider_raw_records` | Original payload, **only if the contract allows it**. `expires_at` enforces retention. | CHECK: `payload` or `storage_uri` |
| `flight_snapshots` | The flight's observed state at an instant: the provider's original status (`provider_status_raw`), diversion flag (`provider_reports_diversion`), reported destination, times and actual landing. | Unique on (`flight_id`, `provider_id`, `observed_at`), which makes reprocessing idempotent |
| `flight_positions` | Positions (lat/lon, altitude, speed, heading). | Unique on (`flight_id`, `provider_id`, `observed_at`) |
| `flight_plans` | Filed route (fixes) and alternates, **only if the provider sends them**. Alternates never confirm a diversion. | Unique on (`flight_id`, `provider_id`, `observed_at`) |
| `flight_events` | A diversion or return-to-origin occurrence, with state, candidate airport, confidence and actual landing. | See below |
| `event_evidence` | Evidence behind the event (append-only). | FK to the source snapshot, when there is one |
| `event_state_changes` | History of changes in state, candidate airport and confidence. | Index on (`event_id`, `changed_at`) |
| `alerts` | The event as shown on the dashboard. | `event_id` unique; index on (`status`, `closes_at`) |

### `flight_events` in detail

- **Occurrence key:** (`flight_id`, `occurrence_seq`). A flight's first occurrence has
  `occurrence_seq = 1`. If it closes and another one appears on the same flight, the new one
  gets `2`.
- **One active event per flight:** partial unique index on `flight_id` where `state <> 'closed'`.
  Restarting the worker or reprocessing the same response cannot open a second event.
- **States:** `possible` → `confirmed` → `landed` → `closed`. States never go backwards
  (`app.domain.models.can_transition`). `closed` also covers dismissing a hypothesis
  (`closure_reason = 'dismissed'`, for example a flight that circled and resumed its destination).
- **Candidate airport:** `candidate_airport_id` always comes with `candidate_airport_source`
  (`observed` or `inferred`). Only `observed` can be shown as a confirmed destination.
- **Provider latency:** `provider_signal_observed_at` and `provider_signal_received_at` record
  the first explicit diversion signal. Compared with `detected_at` (trajectory inference), they
  measure whether the provider reports during the flight or only after landing.
- **Landing:** the `landed` state requires `actual_landing_airport_id` and `actual_landing_at`.
  `actual_landing_source` says whether the landing was reported by the provider (`observed`) or
  inferred from the trajectory (`inferred`); migration `0002`. Per decision D15, only the
  provider sets the landing today.
- **No landing reported:** `closure_reason = 'no_landing_reported'` closes the event 3 h after
  the last data (D16; migration `0002`).
- **Closing:** `alerts.closes_at = actual_landing_at + 30 min`
  (`POST_LANDING_WINDOW_MINUTES`), computed from the actual landing time, even if that
  information arrives late.

## Mapping to the providers evaluated

The model stays vendor-agnostic, but covers what the
[API comparison](https://claude.ai/artifact/RSzBr47ahhwx8xre9rVnrB) found:

| Provider situation | Where it fits in the model |
| --- | --- |
| Explicit diversion flag (e.g. `diverted` in AeroAPI) | `flight_snapshots.provider_reports_diversion` |
| Actual destination different from the planned one (e.g. `destination_icao_actual` in Flightradar24) | `flight_snapshots.reported_destination_airport_id` / `actual_arrival_airport_id` |
| Status in its own code (e.g. `D`/`R` in Cirium) | `flight_snapshots.provider_status_raw`; the adapter translates it to the flag |
| Diverted flight returned with the same ID, or a continuation with another ID | `flight_external_ids` (several IDs per flight; one ID never points to two flights) |
| Filed route and alternates | `flight_plans` |
| Times in the diversion airport's time zone | Normalized to UTC in the canonical model |

## Modeling decisions

- **UUID** primary keys on every table, generated by the application.
- **Time zone-aware timestamps** (`timestamptz`) everywhere, normalized to UTC in the canonical
  model (some providers switch to the diversion airport's time zone). Observed records keep the
  instant at the source (`observed_at`) and when it was received (`received_at`/`recorded_at`).
- **Enums as text with CHECK**, instead of native PostgreSQL `ENUM` types, so they are easier to
  evolve through migrations.
- **Standard constraint names** (`pk_`, `fk_`, `uq_`, `ix_`, `ck_`) for stable migrations.
- **Snapshots only store observed values.** Nothing inferred goes into these tables.

## Open items (depend on open decisions)

- **Flight identity and codeshare:** the current key is provisional. How to handle codeshare and
  flight number changes is still open. `flight_external_ids` already allows several IDs per flight.
- **Retention:** retention for `provider_raw_records`, `flight_positions` and `flight_snapshots`
  depends on the provider contract.
- **Partitioning `flight_positions`:** evaluate once there is real volume.
- **Airport load:** OurAirports, large and medium airports only (D20, Q9), via
  `scripts/load_airports.py`.
