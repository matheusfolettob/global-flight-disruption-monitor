"""Configuração da aplicação, lida de variáveis de ambiente (ou do arquivo .env)."""

from datetime import datetime
from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm"

    # Provedor de dados ativo: simulator ou flightradar24 (D1).
    provider: str = "simulator"

    # Companhias monitoradas, códigos ICAO separados por vírgula (Q4, Q5: Vueling primeiro).
    monitored_airlines: str = "VLG"

    # Chaves dos provedores reais (D1). Ficam só no .env, nunca no Git.
    fr24_api_token: SecretStr | None = None
    # sandbox: token de sandbox do FR24, dados fixos e sem custo, para validar a integração.
    # production: dados reais, consome créditos do plano Explorer.
    fr24_env: Literal["sandbox", "production"] = "sandbox"
    # Prefixo do sandbox na URL do FR24. Mude só se o painel da API mostrar outro caminho.
    fr24_sandbox_path: str = "/api/sandbox"
    aeroapi_key: SecretStr | None = None

    # Instante de decolagem de referência dos cenários do simulador. Vazio = quando o
    # worker sobe (os cenários acontecem "ao vivo" a partir daí).
    simulator_anchor: datetime | None = None

    # Frequência inicial de ingestão definida na especificação.
    polling_interval_minutes: int = 15

    # Janela, após o horário REAL do pouso, em que o alerta continua ativo.
    post_landing_window_minutes: int = 30

    # Evento sem pouso informado é encerrado após este tempo sem dados do voo (D16).
    stale_event_timeout_minutes: int = 180

    api_base_url: str = "http://localhost:8000"


@lru_cache
def get_settings() -> Settings:
    return Settings()
