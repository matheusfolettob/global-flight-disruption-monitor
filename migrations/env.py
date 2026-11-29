"""Alembic environment: URL from DATABASE_URL (or -x url=...), metadata from app.storage."""

from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.storage.tables import Base

config = context.config
url = context.get_x_argument(as_dictionary=True).get("url") or get_settings().database_url


def run() -> None:
    if context.is_offline_mode():
        context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()


run()
