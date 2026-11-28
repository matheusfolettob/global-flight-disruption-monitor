"""Configuração da aplicação, lida de variáveis de ambiente (ou do arquivo .env)."""

from datetime import datetime
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"

    database_url: str = "postgresql+psycopg://gfdm:gfdm@localhost:5432/gfdm"

    # Provedor de dados ativo. Enquanto nenhum fornecedor for escolhido, usa-se o simulador.
    provider: str = "simulator"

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
