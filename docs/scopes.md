# Local MVP scopes

The MVP runs on Matheus's Mac, with one command to start and another to stop. It follows
Vueling flights (domestic and international) every 15 minutes and shows diversions on a
dashboard. Cost stays at up to US$ 20/month.

Each package below becomes a small PR, and each PR opens with a flowchart (Q28). The MVP is
done when the simulated scenarios are correct, and when a week with real data has detected at
least one real diversion, checked by hand on FlightAware or Flightradar24 (Q24, Q25).

## Overview

```mermaid
flowchart LR
    P1[1 · Alert cycle] --> P2[2 · Vueling simulator<br/>and airports]
    P2 --> P3[3 · Single command]
    P3 --> P4[4 · Dashboard]
    P4 --> P5[5 · Flightradar24]
    P5 --> P6[6 · AeroAPI<br/>cross-check]
    P6 --> P7[7 · Week with<br/>real data]
    K([Matheus creates the<br/>API accounts]) -.-> P5
```

Packages 1 to 4 need no account. By the time package 5 starts, the keys must be in `.env`.

## 1 · Alert cycle

Puts the existing pieces together: on each cycle it fetches the flights from the provider,
stores what came back, runs the detection engine and stores the result. Running the same cycle
twice duplicates nothing, and the worker picks up where it left off after a restart.

```mermaid
flowchart TD
    A[Every 15 min] --> B[Provider: Vueling flights in the air]
    B --> C[Store the flight, what the provider said and the positions]
    C --> D[Detection engine]
    D --> E{Did anything change?}
    E -- Yes --> F[Store the event, history and alert]
    E -- No --> G[Nothing to store]
    F --> H[Close events with 3 h without data - D16]
    G --> H
    H --> I[Record the cycle: time, counts and errors]
```

**Status:** done (`app/alerts/cycle.py`). For now each flight has at most one occurrence; a
second diversion on the same flight comes after the MVP.

**Deliverable:** the worker runs with the simulator, and the database holds the correct alerts
for the scenarios. **Tests:** repeated cycle without duplicates and a restart in the middle of
an event (Q26).

## 2 · Vueling simulator and airports

Switches the test scenarios to fictional Vueling flights, with Barcelona as the hub, and loads
the OurAirports airport list. Only large and medium airports can be a candidate alternate (Q9).

```mermaid
flowchart TD
    A[OurAirports file] --> B{Large or medium airport,<br/>with an ICAO code?}
    B -- Yes --> C[Airports table]
    B -- No --> D[Ignore]
    C --> E[Vueling scenarios:<br/>normal, holding, diversion, return,<br/>alternate change, late confirmation,<br/>stop and continue]
    E --> F[Detection engine]
```

**Status:** done. To load the airports: `python scripts/load_airports.py`.

**Deliverable:** `scripts/load_airports` (no key, public file) and the 7 scenarios on Vueling
routes around Barcelona, Madrid and Alicante.

## 3 · Single command

One command starts everything and another stops everything (Q13, Q15). The monitor only runs
while Matheus wants it to. Gaps while the Mac is off are accepted (Q14).

```mermaid
flowchart LR
    A[scripts/start.sh] --> B[Docker Compose:<br/>database, worker, API, dashboard]
    B --> C[Database migrations]
    C --> D[Dashboard at localhost:8501]
    E[scripts/stop.sh] --> F[Stops everything; data is kept]
```

**Status:** done ([running locally](running-locally.md)) and running on Matheus's Mac.

**Deliverable:** the two scripts, images that work on Apple-chip Macs (Q10) and the short
"running locally" guide (Q33).

## 4 · Dashboard

```mermaid
flowchart TD
    A[Dashboard, refreshes every 1 min] --> B[Counter of flights tracked]
    A --> C[Active alerts list + map beside it]
    C --> D{Data older than 30 min?}
    D -- Yes --> E[Highlight: 'updated X min ago']
    D -- No --> F[Show 'updated X min ago']
    C --> G[Alert detail:<br/>track on the map, airports, timeline,<br/>confidence band]
    A --> H[History: everything, filtered<br/>by date and airline]
```

**Status:** done ([dashboard screens](dashboard-screens.md)).

**Deliverable:** the API endpoints the dashboard uses (active alerts, detail and history) and
the interface. It shows only alerts, no flights without an alert (Q20), and has no CSV export
(Q22). Includes the short "dashboard screens" guide (Q33).

## 5 · Flightradar24 Explorer (main source)

```mermaid
flowchart TD
    A[FR24_API_TOKEN key in .env] --> B[Fetch Vueling flights in the air]
    B --> C[Fetch each flight's positions]
    C --> D[Translate to the system's model:<br/>reported destination, actual landing, times in UTC]
    D --> E[Alert cycle]
    B --> F[Count the credits spent in the cycle]
```

**Status:** done; the sandbox token works (`python -m app.providers.fr24.check`).

**Deliverable:** the adapter with `PROVIDER=flightradar24`. It is first validated with the
sandbox token (`FR24_ENV=sandbox`: fixed data, no cost) and only then runs in production. Tests
use recorded responses, without calling the API. **Note:** Flightradar24 has no explicit
diversion flag; the signal comes from the reported destination being different from the planned
one (D9). Whether that field changes during the flight is still to be confirmed.

## 6 · AeroAPI Personal (cross-check)

```mermaid
flowchart TD
    A[Alert opened by Flightradar24<br/>or by the trajectory] --> B[Look up the flight in AeroAPI]
    B --> C{Does AeroAPI flag diverted?}
    C -- Yes --> D[Record when the signal arrived<br/>at each provider]
    C -- No --> E[Record the disagreement]
```

**Deliverable:** the adapter with the `AEROAPI_KEY` key in `.env`. It only looks up flights that
already have an alert, to stay within the free US$ 5 a month. The result is used to compare the
providers, not to open alerts.

## 7 · Week with real data

Run the monitor for a week with Flightradar24, check every alert by hand and tune the detection
limits (D10).

## Out of the MVP

Delays and cancellations (Q8), CSV export (Q22), automatic spending cap (Q3), the Wingbits
antenna, AWS (D25) and the formal requirements catalog (Q32).
