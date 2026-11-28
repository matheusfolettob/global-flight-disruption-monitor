# Dashboard screens

The dashboard is at http://localhost:8000, served by the API itself (`app/web/`). It refreshes
every minute, all times are in UTC (D23), and airports and flights are shown with IATA codes
(BCN, VY 9600). It only reads the API; the worker is what writes the data.

```mermaid
flowchart LR
    W[Worker writes to the database] --> A[API]
    A -->|/summary| T[Header: counters,<br/>last cycle, UTC clock]
    A -->|/flights/live| M[Map: all flights<br/>in the air]
    A -->|/alerts?status=active| C[Alert center<br/>on the right]
    C -->|click an alert| D[Alert page #alert-id:<br/>track, timeline, evidence]
    A -->|/flights/id/track| M
    A -->|/alerts?status=closed| H[History tab:<br/>date and airline filters]
    H -->|click a row| D
```

## Live

- **Header:** flights tracked, active alerts, when the last cycle ran and the UTC clock. A
  button switches between the dark theme (default) and the light one.
- **Map in the center:** every flight in the air. The "With alert only" chip hides the rest.
  Click a flight to see its path. Zoom with the buttons or the mouse.
- **Alert center on the right:** one card per active alert, with the flight, planned route,
  state, where the aircraft is heading and how long ago the last data arrived. With more than
  30 minutes without new data, the time is highlighted (Q18).
- **"Heading to":** "confirmed" when the airport came from the provider or the aircraft was
  seen on the ground there (D9); "estimated" when it comes only from the trajectory, with a
  low, medium or high confidence band (D11). An estimated airport is never shown as confirmed.

## Alert page

Each alert has its own page (`#alert-<id>`): the track on the map (Q17), origin, planned
destination and candidate airport, the times (detection, landing, leaving the list), the
timeline of each state change and the evidence.

## History

A tab with closed alerts, filtered by period and airline (IATA code, for example `VY`). The
table shows where the flight landed and why the alert closed: 30 min after landing, dismissed,
or no landing reported. Click a row to open the alert page.
