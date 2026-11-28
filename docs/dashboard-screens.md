# Dashboard screens

The dashboard is at http://localhost:8501 and refreshes itself every minute. All times are in
UTC (D23). It only reads the API; the worker is what writes the data.

```mermaid
flowchart LR
    W[Worker writes to the database] --> A[API]
    A -->|/summary| T[Header: flights tracked,<br/>active alerts, last cycle]
    A -->|/alerts?status=active| L[Active alerts tab:<br/>list + map]
    L -->|click a row| D[Detail: track on the map,<br/>timeline, evidence]
    A -->|/alerts?status=closed| H[History tab:<br/>date and airline filters]
    H -->|click a row| D
```

![Active alerts tab with the detail open](img/dashboard-active.png)

*Screenshot taken with the simulator, before the interface was translated. The map background
did not load in that environment; on the Mac it does.*

## "Active alerts" tab

- **Header:** how many flights the last cycle received, how many alerts are active, and how
  long ago the last cycle ran. Only alerts are listed; flights without an alert only count
  toward the counter (Q20).
- **List:** flight, planned route, state, where the aircraft is heading, confidence and how
  long ago the last data arrived. With more than 30 minutes without new data, the "Updated"
  cell turns orange (Q18).
- **"Heading to":** shows "confirmed" when the airport came from the provider or the aircraft
  was seen on the ground there (D9), and "estimated" when the airport comes only from the
  trajectory. An estimated airport is never shown as confirmed.
- **Confidence:** only for an estimated airport, in low, medium and high bands (D11).
- **Map beside it:** each aircraft's current position (black) linked to the airport it is
  heading to (red if confirmed, orange if estimated), and the planned destination (blue).

## Alert detail

Click a row. It shows the track on the map (Q17), the origin, the planned destination and the
candidate airport. Beside them are the times (detection, landing, leaving the list), the
timeline of each state change and the evidence.

## "History" tab

Closed alerts, filtered by period (default: last 30 days) and by airline (ICAO code, for
example `VLG`). The list shows where the flight landed and why the alert closed: 30 min after
landing, dismissed, or no landing reported. Click a row to see the detail.
