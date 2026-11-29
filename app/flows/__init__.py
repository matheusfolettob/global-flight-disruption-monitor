"""The three flows that connect the sources (see docs/architecture.md).

1. ``positions.collect``: positions of the monitored airlines, primary source with a backup.
2. ``routes.identify``: planned origin and destination of each new callsign.
3. ``confirmation.confirm``: what the providers say about a suspected flight.

Flows never raise for a source failure: they record it in the result and carry on, so one
source being down or out of quota never stops the cycle.
"""
