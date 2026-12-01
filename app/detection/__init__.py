"""Diversion detection: pure functions, no network and no database.

- ``clues.find`` looks at the sparse 15-minute snapshot and says whether a flight deserves a
  closer look (the watch, every 2 minutes).
- ``engine.evaluate`` takes one flight (route + recent positions), its current event and what
  the providers said, and returns the updated event. The jobs store the result.
"""
