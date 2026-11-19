from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from backend.config import Settings
from backend.integrations.fake_broker import FakeBroker
from backend.seed import build
from backend.store import Store

NOW = datetime(2026, 11, 18, 12, 0, tzinfo=UTC)


@pytest.fixture
def seeded() -> tuple[Store, FakeBroker]:
    return build(Settings(_env_file=None))  # type: ignore[call-arg]


@pytest.fixture
def client():
    from backend.main import app

    with TestClient(app) as c:
        yield c


def login(c: TestClient, role: str) -> None:
    r = c.post("/api/auth/login", json={"email": f"{role}@corgi.demo", "password": "demo1234"})
    assert r.status_code == 200, r.text
