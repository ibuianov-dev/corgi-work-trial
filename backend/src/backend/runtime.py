"""Process-wide helpers: the clock, the custodian clients, seeding."""

import logging
from typing import Any

from backend.clock import now
from backend.config import get_settings
from backend.integrations.alpaca import AlpacaClient, LogFn
from backend.integrations.custodian import Custodians
from backend.integrations.plaid import PlaidClient
from backend.models import IntegrationLog
from backend.seed import make_broker, seed
from backend.store import DB, Store

log = logging.getLogger(__name__)


def call_logger(service: str) -> LogFn:
    """A logger that writes one sanitized external call to integration_log, in its own
    transaction, so the evidence survives even when the request that made the call rolls back."""

    def record(method: str, path: str, status: int | None, body: dict[str, Any]) -> None:
        try:
            with DB.tx() as s:
                s.add(IntegrationLog(now(), "out", service, f"{method} {path}", status, body))
        except Exception:  # logging must never break a money flow
            log.exception("could not write integration_log")

    return record


record_integration_call = call_logger("alpaca")  # used by alpaca_setup


def alpaca_client() -> AlpacaClient | None:
    st = get_settings()
    if not (st.alpaca_api_key and st.alpaca_api_secret):
        return None
    return AlpacaClient(st.alpaca_api_key, st.alpaca_api_secret, st.alpaca_base_url, log=record_integration_call)


def plaid_client() -> PlaidClient | None:
    st = get_settings()
    return PlaidClient(st.plaid_client_id, st.plaid_secret, log=call_logger("plaid")) if st.plaid_enabled else None


def get_custodians(s: Store) -> Custodians:
    """The custodians for this request: simulated always, Alpaca when configured."""
    st = get_settings()
    client = alpaca_client() if st.alpaca_enabled else None
    return Custodians(sim=make_broker(s, st), alpaca=client, live_account_id=st.alpaca_account_id or None)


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


__all__ = ["now", "get_custodians", "reset", "ensure_seeded", "alpaca_client", "plaid_client"]
