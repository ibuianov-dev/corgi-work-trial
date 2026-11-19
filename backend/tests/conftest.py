"""Tests run against a throwaway local Postgres, never Supabase.

  docker run -d --name corgi-test-db -e POSTGRES_PASSWORD=test -e POSTGRES_DB=corgi_test \
    -p 54329:5432 postgres:17-alpine
"""

import argparse
import os
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:test@localhost:54329/corgi_test")
if "supabase" in TEST_DB:
    raise RuntimeError("Refusing to run tests against Supabase. Point TEST_DATABASE_URL at a local database.")
# Environment beats .env, so nothing in the test run can reach the real database.
os.environ["DATABASE_URL"] = TEST_DB
os.environ["DATABASE_URL_DIRECT"] = TEST_DB
# No network in tests: real Alpaca and Plaid are off; live behavior is tested with fake transports.
for _key in (
    "ALPACA_API_KEY", "ALPACA_API_SECRET", "ALPACA_ACCOUNT_ID", "PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_WEBHOOK_URL",
):  # fmt: skip
    os.environ[_key] = ""

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from backend.integrations.custodian import Custodians  # noqa: E402
from backend.runtime import get_custodians, reset  # noqa: E402
from backend.store import DB, Store, sqlalchemy_url  # noqa: E402

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)
BACKEND = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    """Fresh schema built by the real migrations (so they're tested too)."""
    engine = create_engine(sqlalchemy_url(TEST_DB))
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    engine.dispose()
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    cfg.cmd_opts = argparse.Namespace(x=[f"url={TEST_DB}"])
    command.upgrade(cfg, "head")
    DB.configure(TEST_DB)
    yield


@pytest.fixture
def seeded() -> Iterator[tuple[Store, Custodians]]:
    """A freshly seeded database and an open transaction on it (committed at the end)."""
    reset()
    with DB.tx() as s:
        yield s, get_custodians(s)


@pytest.fixture
def client() -> Iterator[TestClient]:
    reset()
    from backend.main import app

    with TestClient(app) as c:
        yield c


def login(c: TestClient, role: str) -> None:
    r = c.post("/api/auth/login", json={"email": f"{role}@corgi.demo", "password": "demo1234"})
    assert r.status_code == 200, r.text


def fund(s, c, amount: str = "3000.00") -> None:
    """The seeded story ends fully invested ($0 cash). Add simulated cash and let it settle."""
    from datetime import timedelta
    from decimal import Decimal

    from backend import services

    services.deposit(s, c, s.accounts["A-1"], Decimal(amount), NOW - timedelta(hours=1))
    services.sync(s, c, NOW)
