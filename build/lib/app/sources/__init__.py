"""Clients for the external data sources, one module per source.

Every client returns the canonical models in ``app.sources.models`` and charges its calls to
a ``Budget`` before making them, so a source never goes over its plan.
"""
