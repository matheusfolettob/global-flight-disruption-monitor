"""Ponto de entrada da API (FastAPI)."""

from fastapi import FastAPI

from app import __version__
from app.core.logging import setup_logging

setup_logging()

app = FastAPI(title="Global Flight Disruption Monitor", version=__version__)


@app.get("/health")
def health() -> dict[str, str]:
    """Saúde da aplicação. A verificação do banco entra quando a persistência existir."""
    return {"status": "ok", "version": __version__}
