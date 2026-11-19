"""Process-wide state: the in-memory DB and the simulated custodian. Reset re-seeds both."""

from datetime import UTC, datetime

from backend.config import get_settings
from backend.integrations.fake_broker import FakeBroker
from backend.seed import build
from backend.store import DB


class _Runtime:
    broker: FakeBroker | None = None


RUNTIME = _Runtime()


def reset() -> None:
    store, broker = build(get_settings())
    DB.replace(store)
    RUNTIME.broker = broker


def get_broker() -> FakeBroker:
    if RUNTIME.broker is None:
        reset()
    assert RUNTIME.broker is not None
    return RUNTIME.broker


def now() -> datetime:
    return datetime.now(UTC)
