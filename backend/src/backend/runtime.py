"""Process-wide helpers: the clock, the custodian client, seeding."""

from backend.clock import now  # noqa: F401  (re-exported for routes)
from backend.config import get_settings
from backend.integrations.fake_broker import FakeBroker
from backend.seed import make_broker, seed
from backend.store import DB, Store


def get_broker(s: Store) -> FakeBroker:
    """The custodian client for this request (simulated for now; Alpaca later)."""
    return make_broker(s, get_settings())


def reset() -> None:
    """Wipe every table and replay the demo story, in one transaction."""
    with DB.tx() as s:
        s.truncate_all()
        seed(s, get_settings())


def ensure_seeded() -> None:
    """Seed an empty database (first deploy). Never touches existing data."""
    with DB.tx() as s:
        if s.is_empty():
            seed(s, get_settings())
