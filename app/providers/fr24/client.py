"""Cliente HTTP mínimo da API do Flightradar24 (plano Explorer).

Caminhos, cabeçalhos e campos seguem o SDK oficial em Python (``fr24sdk`` 0.3.1):
- ``GET /api/live/flight-positions/full``: voos no ar agora (filtro ``operating_as``);
- ``GET /api/flight-summary/full``: decolagem, pouso e destino real (``flight_ids``);
- ``GET /api/flight-tracks``: trilha completa de um voo (``flight_id``).

O sandbox (``FR24_ENV=sandbox``) devolve dados fixos, sem custo. O prefixo dele é
configurável em ``FR24_SANDBOX_PATH`` porque não está no SDK.
"""

import logging

import httpx

from app.providers.base import (
    ProviderError,
    ProviderRateLimitedError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)

logger = logging.getLogger(__name__)

BASE_URL = "https://fr24api.flightradar24.com"
MAX_IDS_PER_CALL = 15  # limite do SDK para listas em query string


class FR24Client:
    def __init__(
        self,
        token: str,
        sandbox: bool,
        base_url: str = BASE_URL,
        sandbox_path: str = "/api/sandbox",
        timeout: float = 30,
        http: httpx.Client | None = None,
    ):
        self.prefix = sandbox_path.rstrip("/") if sandbox else "/api"
        self._http = http or httpx.Client(base_url=base_url, timeout=timeout)
        self._headers = {
            "Accept": "application/json",
            "Accept-Version": "v1",
            "Authorization": f"Bearer {token}",
        }
        self.calls = 0
        """Chamadas feitas desde o início do processo (para acompanhar o gasto de créditos)."""

    def _get(self, path: str, params: dict) -> list[dict]:
        url = f"{self.prefix}{path}"
        self.calls += 1
        try:
            response = self._http.get(url, params=params, headers=self._headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError(f"FR24 {url}: tempo esgotado") from exc
        except httpx.HTTPError as exc:
            raise ProviderUnavailableError(f"FR24 {url}: {exc}") from exc
        status = response.status_code
        if status == 429:
            retry = response.headers.get("Retry-After")
            raise ProviderRateLimitedError(
                "FR24: limite de chamadas", float(retry) if retry and retry.isdigit() else None
            )
        if status in (401, 403):
            raise ProviderError(f"FR24 {url}: token recusado ({status}); confira FR24_API_TOKEN")
        if status == 402:
            raise ProviderError("FR24: créditos do plano esgotados (402)")
        if status >= 500:
            raise ProviderUnavailableError(f"FR24 {url}: erro {status}")
        if status >= 400:
            raise ProviderError(f"FR24 {url}: erro {status}: {response.text[:300]}")
        body = response.json()
        return body.get("data") or [] if isinstance(body, dict) else []

    def live_positions(self, operating_as: list[str]) -> list[dict]:
        return self._get("/live/flight-positions/full", {"operating_as": ",".join(operating_as)})

    def flight_summaries(self, fr24_ids: list[str]) -> list[dict]:
        rows: list[dict] = []
        for i in range(0, len(fr24_ids), MAX_IDS_PER_CALL):
            chunk = fr24_ids[i : i + MAX_IDS_PER_CALL]
            rows.extend(self._get("/flight-summary/full", {"flight_ids": ",".join(chunk)}))
        return rows

    def flight_track(self, fr24_id: str) -> list[dict]:
        data = self._get("/flight-tracks", {"flight_id": fr24_id})
        return (data[0].get("tracks") or []) if data else []
