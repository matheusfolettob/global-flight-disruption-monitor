"""Diversion detection: pure functions, no network and no database.

``engine.evaluate`` takes one flight (route + recent positions), its current event and what
the providers said, and returns the updated event. The cycle stores the result.
"""
