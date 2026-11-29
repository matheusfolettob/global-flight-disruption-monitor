"""Configuração da aplicação, lida de variáveis de ambiente (ou do arquivo .env)."""

from datetime import datetime
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # env_ignore_empty: "SIMULATOR_ANCHOR=" (vazio) vale como não definido, em vez de erro.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    app_env: str = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm"

    # Provedor de dados ativo: simulator ou flightradar24 (D1).
    provider: str = "simulator"

    # Companhias monitoradas, códigos ICAO separados por vírgula (Q4, Q5: Vueling primeiro).
    monitored_airlines: str = "VLG"

    # Chaves dos provedores reais (D1). Ficam só no .env, nunca no Git.
    fr24_api_token: SecretStr | None = None
    # Só um rótulo: o que define sandbox ou produção é o próprio token (mesma URL).
    # sandbox: dados fixos, sem custo. production: dados reais, consome créditos do Explorer.
    fr24_env: Literal["sandbox", "production"] = "sandbox"
    # How the FR24 cycle collects: "summary" (flight summary light, 1 credit per flight, no
    # live positions) or "positions" (live positions full, 8 credits per flight).
    fr24_collection: Literal["summary", "positions"] = "summary"
    # Pause FR24 collection once the last 24 h spent this many credits (0 = no cap).
    fr24_daily_credit_cap: int = 15000
    # Most flights FR24 returns per airline in a live positions call (FR24 sends 20 when no
    # limit is given; its maximum is 30000). Each flight costs 8 credits per cycle.
    fr24_max_flights_per_airline: int = 30000
    # "Response limit" of the FR24 plan: flights per answer at most, whatever ``limit`` says
    # (Explorer 20, Essential 300, Advanced unlimited = 0). A full answer splits the area.
    fr24_response_limit: int = 20
    # Live positions of the full search: "light" (6 credits per flight: position, callsign,
    # squawk; origin, destination and aircraft come from one flight summary light per new
    # flight) or "full" (8 credits: also FR24's current destination on every cycle).
    fr24_positions_detail: Literal["light", "full"] = "light"
    # Credits in the FR24 plan per month (Explorer account shows 60,000), for the dashboard meter.
    fr24_monthly_allowance: int = 60000
    aeroapi_key: SecretStr | None = None

    # OpenSky Network (free live positions for the map and trajectory detection). Create an API
    # client in your OpenSky account; empty = OpenSky off.
    opensky_client_id: str | None = None
    opensky_client_secret: SecretStr | None = None
    opensky_interval_minutes: int = 2
    # Bounding box lamin,lomin,lamax,lomax: Europe, Canaries and North Africa (4 credits/call).
    opensky_bbox: str = "27,-19,62,33"
    # OpenSky daily allowance (Standard account: 4,000) and the reserve kept untouched: positions
    # pause when fewer credits than this are left today.
    opensky_daily_credits: int = 4000
    opensky_credit_reserve: int = 200

    # Collection method used until one is picked in the dashboard: "fr24" or "hybrid".
    collection_method: Literal["fr24", "hybrid"] = "fr24"

    # Instante de decolagem de referência dos cenários do simulador. Vazio = quando o
    # worker sobe (os cenários acontecem "ao vivo" a partir daí).
    simulator_anchor: datetime | None = None
    # Modo demo: os cenários começam já com N minutos de voo (0 = começam ao subir o worker).
    simulator_head_start_minutes: int = 0

    # Frequência inicial de ingestão definida na especificação.
    polling_interval_minutes: int = 15
    # Flightradar24 cycle interval, separate from the simulator's: each FR24 cycle costs about
    # 1 credit per flight in the air, so it never follows a short demo POLLING_INTERVAL_MINUTES.
    fr24_interval_minutes: int = 15
    # "Flightradar24 only": flights with an open event are read again every this many
    # minutes between full cycles (0 = off). About 7 credits per flight per read.
    fr24_fast_interval_minutes: int = 1

    # Janela, após o horário REAL do pouso, em que o alerta continua ativo.
    post_landing_window_minutes: int = 30

    # Evento sem pouso informado é encerrado após este tempo sem dados do voo (D16).
    stale_event_timeout_minutes: int = 180


@lru_cache
def get_settings() -> Settings:
    return Settings()
