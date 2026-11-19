"""Process-wide helpers: the clock, the custodian clients, seeding."""

import logging
from collections.abc import Callable
from typing import Any

from backend.clock import now
from backend.config import get_settings
from backend.integrations.alpaca import AlpacaClient, LogFn
from backend.integrations.custodian import Custodians
from backend.integrations.plaid import PlaidClient
from backend.models import IntegrationLog
from backend.money import D
from backend.seed import make_broker, seed
from backend.store import DB, Store

log = logging.getLogger(__name__)


def call_logger(service: str, direction: str = "out") -> LogFn:
    """A logger that writes one sanitized external call (`out`) or webhook (`in`) to integration_log,
    in its own transaction, so the evidence survives even when the request rolls back."""

    def record(method: str, path: str, status: int | None, body: dict[str, Any]) -> None:
        try:
            with DB.tx() as s:
                s.add(IntegrationLog(now(), direction, service, f"{method} {path}", status, body))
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


# Transfer statuses Alpaca still lets us cancel.
_CANCELLABLE_TRANSFERS = {"QUEUED", "APPROVAL_PENDING", "PENDING", "SENT_TO_CLEARING"}


def sweep_live_account() -> list[str]:
    """Best-effort: empty the reused Alpaca sandbox account so a reset starts at $0 there too.
    Cancels open orders and in-flight deposits, sells positions (fills only in market hours) and
    journals the remaining cash to the firm account (ALPACA_FIRM_ACCOUNT_ID). Returns what it couldn't do."""
    st, client = get_settings(), alpaca_client()
    if client is None or not st.alpaca_enabled:
        return []
    aid, problems = st.alpaca_account_id, []

    def attempt(what: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except Exception as e:  # sandbox hiccups must not block a demo reset
            log.warning("reset sweep: %s failed: %s", what, e)
            problems.append(f"{what}: {e}")

    attempt("cancel open orders", lambda: client.cancel_open_orders(aid))
    if positions := _try(lambda: client.positions(aid), problems):
        attempt("close positions", lambda: client.close_all_positions(aid))
        problems.append(f"{len(positions)} position(s) sold at market; cash arrives when they fill")
    for t in _try(lambda: client.list_transfers(aid), problems) or []:
        if t.get("direction") == "INCOMING" and t.get("status") in _CANCELLABLE_TRANSFERS:
            attempt(f"cancel transfer {t['id']}", lambda t=t: client.cancel_transfer(aid, t["id"]))
    acct = _try(lambda: client.trading_account(aid), problems) or {}
    cash = D(acct.get("cash") or "0")
    if cash > 0 and not st.alpaca_firm_account_id:
        problems.append(f"${cash} left at Alpaca: set ALPACA_FIRM_ACCOUNT_ID so reset can journal it out")
    elif cash > 0:
        attempt(f"journal ${cash} to firm", lambda: client.journal_cash(aid, st.alpaca_firm_account_id, cash))
    return problems


def _try(fn: Callable[[], Any], problems: list[str]) -> Any:
    try:
        return fn()
    except Exception as e:
        problems.append(str(e))
        return None


def reset() -> None:
    """Empty the live Alpaca account, then wipe every table and replay the demo story."""
    for p in sweep_live_account():
        log.warning("reset sweep: %s", p)
    swept_at = now()  # after the sweep, so its own sell orders count as the earlier run's
    with DB.tx() as s:
        s.truncate_all()
        seed(s, get_settings())
        for account in s.accounts.values():
            account.live_since = swept_at


def ensure_seeded() -> None:
    """Seed an empty database (first deploy). Never touches existing data."""
    with DB.tx() as s:
        if s.is_empty():
            seed(s, get_settings())


__all__ = ["now", "get_custodians", "reset", "ensure_seeded", "alpaca_client", "plaid_client"]
