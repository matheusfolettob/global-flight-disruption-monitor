# Decision log

Product and technical decisions made by Matheus. Each has a code (`D1`, `D2`...) to be cited
in code, PRs and documents. When a decision changes, update its row and record the date.

## Round 1 · 2026-11-28

### Scope and operation

| # | Decision | Choice | Status |
| --- | --- | --- | --- |
| D3 | Who the monitor is for | Personal use and study | Decided |
| D4 | Monthly budget (data + infrastructure) | Up to US$ 20/month | Decided |
| D5 | Which flights the MVP monitors | Specific airlines (list to be set) | Decided |
| D6 | GitHub Actions (CI) | No CI; tests and lint run locally with `scripts/check.sh` | Decided |
| D7 | PR 1 | Merged | Decided |
| D14 | Update frequency | 15 minutes for all flights | Decided |
| D25 | When to move to AWS | After the local MVP is stable; EC2 + RDS | Decided |

### Detection

| # | Decision | Choice | Status |
| --- | --- | --- | --- |
| D8 | What triggers a possible diversion | Moderate criterion | Decided |
| D9 | What confirms a diversion | The provider OR a landing observed at another airport | Decided |
| D10 | Threshold values | Tune only after testing with real data | Decided |
| D11 | How to show confidence | Low / medium / high bands | Decided |
| D12 | Return to origin in the MVP | Yes, same flow, with its own label | Decided |
| D13 | When to dismiss a hypothesis | No elaborate rule for now; dismiss only if it lands at the planned destination | Open (deferred) |

### Alert cycle

| # | Decision | Choice | Status |
| --- | --- | --- | --- |
| D15 | Source of the actual landing time | Only the provider (the trajectory does not define a landing) | Decided |
| D16 | Landing never reported | Close 3 hours after the flight's last data | Decided |
| D17 | When data becomes "stale" on the dashboard | — | Open (needs explanation) |

### Provider, data and dashboard

| # | Decision | Choice | Status |
| --- | --- | --- | --- |
| D1 | Data vendor | Flightradar24 Explorer (US$ 9/month) as the main source; AeroAPI Personal to cross-check; Wingbits later | Decided (11/28) |
| D2 | Try AeroAPI's free plan before subscribing | AeroAPI Personal is the cross-check for Flightradar24; accounts created once the simulator is ready (Q2) | Decided (11/28) |
| D18 | Identifying codeshare flights | Revisit with real data | Deferred |
| D19 | Data retention | Keep everything for now | Decided |
| D20 | Airport list | OurAirports | Decided |
| D21 | Notification channels besides the dashboard | Only the dashboard in the MVP | Decided |
| D22 | Dashboard access | No login locally; simple password or token on AWS | Decided |
| D23 | Time zone on the dashboard | UTC | Decided |
| D24 | SLA and scale targets | Not now | Deferred |

## Impact on the code

- **D6:** the `.github/workflows/ci.yml` workflow was removed. Before opening a PR, run
  `scripts/check.sh`.
- **D9:** a diversion is confirmed by the provider's signal or when the positions show the
  aircraft on the ground at another airport. In the second case the event goes to `confirmed`,
  with the airport `observed`.
- **D15:** `landed` and the actual landing time come only from the provider. An event
  confirmed by an observed landing stays `confirmed` until the provider reports the landing,
  or until it closes for lack of data (D16).
- **D11:** `app.domain.models.confidence_band()` turns the confidence into low, medium or high.
- **D12:** `return_to_origin` is already its own event type.
- **D16:** `app.detection.engine.expire_stale()` closes events without a reported landing 3
  hours after the last data (`STALE_EVENT_TIMEOUT_MINUTES`).
- **D4 x D1:** AeroAPI Standard (at least US$ 100/month) does not fit the US$ 20 budget. The
  provider choice has to take that into account.

## Round 2 · 2026-11-28

The full answers are in the [local MVP form](https://claude.ai/artifact/43qDmLJ6JG7hE8Qeb4J6W6)
and in the Master Document. The ones that affect the code so far:

- **Q4 and Q5:** start with one airline, Vueling. **Q6:** domestic and international flights.
  The simulator scenarios use Vueling's network around Barcelona.
- **Q7:** an unplanned landing that then continues to the planned destination does not count.
  If the event was confirmed only by an observed landing (no provider signal) and the flight
  lands at the planned destination, it is dismissed (`dismissed`). Scenario `parada_e_segue`
  in the simulator.
- **Q9:** candidate alternates only among large and medium OurAirports airports (applies to
  the airport load, D20).
- **Q18:** the dashboard shows "updated X min ago" and highlights it above 30 min.
- **Q1:** Flightradar24 Explorer as the main source and AeroAPI Personal as the cross-check
  (see D1). The Wingbits antenna comes later. **Q3:** a spending cap is not needed yet.
- **Product name:** always "Global Flight Disruption Monitor". Repository, docs and interface
  in English (11/28).
- **Codes on screen:** never mix IATA and ICAO. Everything shown (API, dashboard, docs,
  messages) uses IATA: BCN, MAD, VY 9600. ICAO stays internal (storage, provider queries,
  `MONITORED_AIRLINES=VLG`). The API fields keep ICAO and the dashboard converts (VLG → VY);
  the texts the engine writes (reasons and evidence) already use IATA, with ICAO only as a
  fallback for an airport without IATA.
- **Collection method (11/28):** both methods stay implemented and are switched in the
  dashboard: Flightradar24 only (`fr24`) and Flightradar24 + OpenSky positions (`hybrid`).
  Each cycle and each event stores the method that produced it, to build a comparison base.
  The FR24 daily credit cap applies in every method; OpenSky positions pause near the end of
  its daily allowance (4,000 credits, Standard account).

## Round 3 · 2026-11-29

- **FR24 response limit:** the Explorer plan answers at most 20 flights per call ("Response
  limit" on the FR24 pricing page: Explorer 20, Essential 300, Advanced unlimited), whatever
  `limit` says. The full search asks each airline separately and splits the world into areas:
  it starts with the four quarters, and any area that answers 20 flights is split in four and
  asked again (down to about 2.8° x 5.6°). The areas that answered below the cap are saved and
  reused next cycle, and four quiet neighbours merge back, so a capped answer is paid once,
  not every cycle. Flights are counted once (by `fr24_id`). `FR24_RESPONSE_LIMIT=20`; with
  Essential set it to 300. Matheus approved the workaround (11/29).
- **Positions light:** the full search reads live positions light (6 credits per flight);
  origin, destination and aircraft come from one flight summary light per new flight (11/29).
- **Raw answers:** every FR24 answer is kept in `provider_raw_records` for 30 days, for
  debugging, then deleted (FR24 storage rule).
