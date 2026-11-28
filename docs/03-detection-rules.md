# 03 · Business rules and event detection (technical layer)

> Complements section 03 of the [master file](referencias/arquivo-do-projeto.html).
> Implementation: `app/detection/engine.py`. Parameters: `app/detection/config.py`.

## Product view

The engine looks at every flight on every cycle and answers three questions:

1. **Is the flight heading to another airport?** First it checks whether the provider said so.
   If not, it looks at the trajectory.
2. **Which airport?** If the provider reported it, or the positions show the aircraft on the
   ground at another airport, the airport is *confirmed*. If it came from the trajectory, it is
   an *estimated destination*, with a confidence level and the evidence behind it.
3. **Has it landed?** It records where and when, according to the provider, and closes the
   alert 30 minutes after the actual landing time. If the provider never reports the landing,
   the alert closes 3 hours after the flight's last data.

Holding or circling near the airport, on its own, does not raise an alert. A flight that seemed
to divert but lands at the planned destination has the hypothesis dismissed.

## How the engine works

`evaluate(snapshot, track, airports, current, now, post_landing_window_minutes)` is a pure
function. It takes the latest snapshot, the recent positions, the airport list and the flight's
current event (if any), and returns the updated event and the reasons for the change. Running it
again with the same input changes nothing; it is idempotent.

### Rules, in order

| # | Rule | Result |
| --- | --- | --- |
| 1 | Provider flags a diversion (`provider_reports_diversion`) or reports a destination other than the planned one | `confirmed`, candidate `observed`, confidence 1.0 (D9) |
| 2 | Trajectory moves away from the planned destination and lines up with another airport | `possible`, candidate `inferred`, computed confidence |
| 3 | Aircraft on the ground at another airport, per the positions (observed landing) | `confirmed`, candidate `observed`, confidence 1.0 (D9), **without** setting the landing or its time (D15) |
| 4 | Provider reports a landing away from the planned destination | `landed`, with the provider's actual airport and time (D9, D15) |
| 5 | Landing at the planned destination for an event that was only inferred, or confirmed only by an observed landing (no provider signal) | `closed`, reason `dismissed` (D13; Q7: a stop that continues to the destination does not count) |
| 6 | `POST_LANDING_WINDOW_MINUTES` have passed since the actual landing time | `closed`, reason `post_landing_window_elapsed` |
| 7 | Event without a reported landing, `STALE_EVENT_TIMEOUT_MINUTES` (180) after the last data | `closed`, reason `no_landing_reported` (D16), via `expire_stale()` |

The dashboard shows confidence in bands (D11, `confidence_band()`): below 0.6 is **low**, 0.6 to
0.8 is **medium**, and 0.8 or more is **high**. The limits are provisional.

If the candidate is the origin airport, the event type is `return_to_origin`. Otherwise it is
`diversion`.

### Rule 2 in detail: inference from the trajectory

It fires when, over the last `trend_window_minutes` of airborne positions:

- the distance to the planned destination grows with every sample (which does not happen in a
  holding pattern);
- the total growth is at least `min_receding_nm`;
- the aircraft is no longer departing from the origin airport.

The candidate is the airport, within `candidate_max_distance_nm`, that the aircraft is getting
closer to and whose bearing differs by at most `candidate_max_bearing_offset_deg` from the
aircraft's heading. When more than one fits, alignment weighs more than proximity. Confidence
starts at `base_inferred_confidence`, rises with distance gained and alignment, and is capped at
`max_inferred_confidence`.

### Guarantees

- **States never go backwards:** `possible → confirmed → landed → closed`.
- **An inferred candidate never replaces one reported by the provider.**
- **Landing and actual time only from the provider** (D15). The aircraft on the ground at
  another airport confirms the diversion (D9), but does not set the landing or its time.
- **Late confirmation:** if the provider confirms after landing, the event gets `confirmed_at`
  and the first provider signal (`provider_signal_*`), without changing the closing time, which
  still counts from the actual landing.
- **Evidence is not repeated:** the same evidence (kind and airport) is stored once, even though
  the flight is evaluated every cycle.

## Results on the simulator scenarios

Evaluating every minute (`tests/test_detection.py`):

| Scenario | First detection | Provider signal | Closing |
| --- | --- | --- | --- |
| Normal route | none | — | — |
| Holding then continues | none | — | — |
| Diversion to alternate | t=44 (from the provider) | t=44 | t=80 (landing t=50 + 30) |
| Return to origin | t=26, possible (trajectory) | t=33 | t=76 |
| Alternate change | t=46, ZAZ inferred; changes to BIO at t=58 | t=85 | t=128 (landing t=98 + 30) |
| Late confirmation | t=51, REU inferred; on the ground at t=56 becomes `confirmed` (D9) | t=76 (after landing) | t=86 (landing t=56 + 30) |
| Stop and continue | t=51, REU inferred; on the ground at t=56 becomes `confirmed` | none | t=100, dismissed on landing in Barcelona (Q7) |

With 15-minute polling, the tests confirm that all of them reach the same final result
(airport, type and closing time) and that the scenarios without a diversion still have no alert.

## Open items

- **Provisional thresholds:** the `DetectionConfig` values were tuned with the simulator only.
  They will be tuned after the test with real data (D10).
- **Flight plan:** filed alternates are not yet used to pick the candidate. Once a provider is
  confirmed to supply them, they can break ties (evidence `flight_plan_alternate`).
- **Conflicting data between providers:** the engine takes one snapshot at a time today.
  Reconciling providers comes when there is more than one.
- **Temporary loss of position:** the window needs at least 3 airborne positions. Large gaps
  only delay the inference; they do not create false positives.
