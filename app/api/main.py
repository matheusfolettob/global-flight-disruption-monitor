"""API do painel (FastAPI). Só leitura: quem grava é o worker."""

import uuid
from datetime import date
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query
from sqlalchemy.orm import Session

from app import __version__
from app.api.schemas import AlertDetail, AlertItem, Summary
from app.core.logging import setup_logging
from app.domain.enums import AlertStatus
from app.repositories import queries
from app.repositories.db import get_session

setup_logging()

app = FastAPI(title="Global Flight Disruption Monitor", version=__version__)

SessionDep = Annotated[Session, Depends(get_session)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@app.get("/summary")
def summary(session: SessionDep) -> Summary:
    """Contadores do topo do painel: voos acompanhados, alertas ativos e último ciclo."""
    return queries.summary(session)


@app.get("/alerts")
def list_alerts(
    session: SessionDep,
    status: AlertStatus | None = None,
    airline: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> list[AlertItem]:
    """Alertas ativos (``status=active``) ou histórico (``status=closed``), com filtros (Q21)."""
    return queries.list_alerts(session, status, airline, date_from, date_to, limit)


@app.get("/alerts/{alert_id}")
def get_alert(alert_id: uuid.UUID, session: SessionDep) -> AlertDetail:
    """Detalhe do alerta: trilha, linha do tempo e evidências."""
    detail = queries.get_alert(session, alert_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="alerta não encontrado")
    return detail
