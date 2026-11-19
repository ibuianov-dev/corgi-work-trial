"""Alembic environment. Uses DATABASE_URL_DIRECT (session pooler / direct), never the
transaction pooler: DDL needs a real session.

  uv run alembic revision --autogenerate -m "..."
  uv run alembic upgrade head
"""

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from backend.config import get_settings
from backend.models import Base
from backend.store import sqlalchemy_url

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _url() -> str:
    # Tests (and one-off runs) can pass -x url=...; otherwise read backend/.env.
    st = get_settings()
    url = context.get_x_argument(as_dictionary=True).get("url") or st.database_url_direct
    if not url and ":6543/" in st.database_url:
        # Supabase: the session pooler (DDL-safe) is the transaction pooler's URL on port 5432.
        url = st.database_url.replace(":6543/", ":5432/")
    if not url:
        raise RuntimeError("Set DATABASE_URL_DIRECT (or a Supabase DATABASE_URL on :6543) in backend/.env.")
    return sqlalchemy_url(url)


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
