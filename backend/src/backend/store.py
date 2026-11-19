"""Postgres access. One `Store` per request, wrapping one SQLAlchemy session and one transaction.

`DB.tx()` commits when the block succeeds and rolls everything back if it raises, so
"store event + post journal + update status" is atomic. Domain code uses the small
dict-like `Table` API below and never builds SQL itself.
"""

import datetime as dt
import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.orm import InstrumentedAttribute, Session, sessionmaker
from sqlalchemy.pool import NullPool

from backend.config import get_settings
from backend.models import (
    Account,
    Base,
    Correction,
    ExternalEvent,
    IdCounter,
    IntegrationLog,
    Journal,
    Order,
    Price,
    StatementVersion,
    SyncCursor,
    Transfer,
    User,
)

# The Alembic revision this code needs (the newest file in migrations/versions). Vercel deploys
# don't run migrations, so /api/health compares this with the database and reports a mismatch.
# tests/test_migrations.py fails if a new migration is added without updating it.
SCHEMA_REVISION = "c3f9a7e2b6d4"


class Table[T]:
    """Dict-like view over one table, cached for the life of the transaction.

    Every insert goes through `__setitem__`, which flushes immediately (so foreign keys
    and the next query see it) and drops the cached listing.
    """

    def __init__(self, session: Session, model: type[T], *order_by: InstrumentedAttribute[Any]) -> None:
        self._s, self._model, self._order_by, self._all = session, model, order_by, None

    def __getitem__(self, key: Any) -> T:
        obj = self._s.get(self._model, key)
        if obj is None:
            raise KeyError(key)
        return obj

    def get(self, key: Any, default: T | None = None) -> T | None:
        return self._s.get(self._model, key) or default

    def __contains__(self, key: Any) -> bool:
        return self._s.get(self._model, key) is not None

    def __setitem__(self, _key: Any, obj: T) -> None:
        self._s.add(obj)
        self._s.flush()
        self._all = None

    def values(self) -> list[T]:
        if self._all is None:
            self._all = list(self._s.scalars(select(self._model).order_by(*self._order_by)))
        return self._all


class Store:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.users = Table(session, User, User.id)
        self.accounts = Table(session, Account, Account.id)
        self.transfers = Table(session, Transfer, Transfer.initiated_at, Transfer.id)
        self.orders = Table(session, Order, Order.submitted_at, Order.id)
        self.events = Table(session, ExternalEvent, ExternalEvent.received_at, ExternalEvent.id)
        self.journals = Table(session, Journal, Journal.posted_at, Journal.id)
        self.statements = Table(session, StatementVersion, StatementVersion.period, StatementVersion.version)
        self.corrections = Table(session, Correction, Correction.created_at, Correction.id)
        self._prices = Table(session, Price, Price.symbol, Price.date)

    @property
    def prices(self) -> list[Price]:
        return self._prices.values()

    def add(self, obj: Any) -> None:
        """Insert any row (used by the seed and the simulated custodian)."""
        self.session.add(obj)
        self.session.flush()

    def next_number(self, prefix: str, start: int = 1) -> int:
        row = self.session.get(IdCounter, prefix, with_for_update=True)
        if row is None:
            row = IdCounter(prefix, start)
            self.session.add(row)
        else:
            row.value += 1
        self.session.flush()
        return row.value

    def next_id(self, prefix: str, start: int = 1) -> str:
        return f"{prefix}-{self.next_number(prefix, start)}"

    def lock_account(self, account_id: str) -> None:
        """Serialize work on one account until this transaction ends (Postgres advisory lock).
        Two concurrent requests polling the custodian would otherwise both process the same
        settlement or fill."""
        self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"account:{account_id}"})

    def event_by_key(self, source: str, external_id: str) -> ExternalEvent | None:
        return self.session.scalar(
            select(ExternalEvent).where(ExternalEvent.source == source, ExternalEvent.external_id == external_id)
        )

    def cursor(self, account_id: str) -> dt.datetime | None:
        row = self.session.get(SyncCursor, account_id)
        return row.polled_at if row else None

    def set_cursor(self, account_id: str, at: dt.datetime) -> None:
        row = self.session.get(SyncCursor, account_id)
        if row is None:
            self.session.add(SyncCursor(account_id, at))
        else:
            row.polled_at = at
        self.session.flush()

    def alpaca_polled_at(self, account_id: str) -> dt.datetime | None:
        row = self.session.get(SyncCursor, account_id)
        return row.alpaca_polled_at if row else None

    def set_alpaca_polled(self, account_id: str, at: dt.datetime) -> None:
        row = self.session.get(SyncCursor, account_id)
        if row is None:
            self.session.add(SyncCursor(account_id, at, alpaca_polled_at=at))
        else:
            row.alpaca_polled_at = at
        self.session.flush()

    def user_by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).where(User.email == email))

    def account_for_user(self, user_id: str) -> Account | None:
        return self.session.scalar(select(Account).where(Account.user_id == user_id))

    def schema_revision(self) -> str | None:
        """The Alembic revision the database is at (None before the first migration)."""
        if self.session.scalar(text("SELECT to_regclass('alembic_version')")) is None:
            return None
        return self.session.scalar(text("SELECT version_num FROM alembic_version"))

    def is_empty(self) -> bool:
        return not self.session.scalar(select(func.count()).select_from(User))

    def truncate_all(self) -> None:
        """Wipe demo data. integration_log is kept: it's the sandbox evidence and must survive resets."""
        keep = {IntegrationLog.__tablename__}
        names = ", ".join(t.name for t in Base.metadata.sorted_tables if t.name not in keep)
        self.session.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


def sqlalchemy_url(url: str) -> str:
    """Supabase gives postgresql://...; SQLAlchemy needs the psycopg 3 driver named."""
    for prefix in ("postgresql://", "postgres://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def make_engine(url: str) -> Engine:
    serverless = bool(os.environ.get("VERCEL"))
    return create_engine(
        sqlalchemy_url(url),
        # Supabase's transaction pooler can't keep prepared statements across transactions.
        connect_args={"prepare_threshold": None},
        pool_pre_ping=True,
        # Serverless: the pooler does the pooling; don't hold connections in a frozen function.
        **({"poolclass": NullPool} if serverless else {"pool_size": 5, "max_overflow": 5}),
    )


class Database:
    def __init__(self) -> None:
        self._engine: Engine | None = None
        self._sessions: sessionmaker[Session] | None = None

    def configure(self, url: str) -> None:
        if self._engine is not None:
            self._engine.dispose()
        self._engine = make_engine(url)
        self._sessions = sessionmaker(self._engine, expire_on_commit=False)

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            url = get_settings().database_url
            if not url:
                raise RuntimeError("DATABASE_URL is not set (see backend/.env.example).")
            self.configure(url)
        assert self._engine is not None
        return self._engine

    @contextmanager
    def tx(self) -> Iterator[Store]:
        self.engine  # noqa: B018 - make sure we're configured
        assert self._sessions is not None
        with self._sessions() as session, session.begin():
            yield Store(session)


DB = Database()
