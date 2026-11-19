"""Ingestion: normalize → dedupe on (source, external_id) → dispatch to domain logic.

Runs inside the caller's transaction, so "store event + post journal + update status"
either all happens or none of it does.
"""

from collections.abc import Callable
from datetime import datetime

from backend.domain import dividends, funding, orders
from backend.integrations import alpaca
from backend.integrations.fake_broker import FakeBroker, to_event
from backend.models import OPEN_ORDER_STATUSES, Account, ExternalEvent, NormalizedEvent
from backend.store import Store

Handler = Callable[[Store, ExternalEvent, datetime], None]


def _recorded(_: Store, ev: ExternalEvent, __: datetime) -> None:
    """Bank-connection events move no money. Their effect (the bank's connection status) needs a
    fresh read from Plaid, so services.handle_plaid_webhook applies it; here they're just logged."""
    ev.status = "processed"


HANDLERS: dict[str, Handler] = {
    "transfer.settled": funding.on_transfer_settled,
    "transfer.failed": funding.on_transfer_failed,
    "order.filled": orders.on_order_filled,
    "order.partially_filled": orders.on_order_partially_filled,
    "order.closed": orders.on_order_closed,
    "dividend.reported": dividends.on_dividend_reported,
    "bank.item_error": _recorded,
    "bank.access_revoked": _recorded,
    "bank.login_repaired": _recorded,
    "bank.pending_disconnect": _recorded,
    "bank.notice": _recorded,
    # "bank.numbers_changed" has no handler: it waits for ops review (pending_review).
}


def ingest(s: Store, n: NormalizedEvent, now: datetime) -> tuple[ExternalEvent, bool]:
    """Returns (event, created). A repeat delivery is counted but has no other effect."""
    existing = s.event_by_key(n.source, n.external_id)
    if existing:
        existing.deliveries += 1
        return existing, False

    ev = ExternalEvent(
        id=s.next_id("E"),
        account_id=n.account_id,
        source=n.source,
        external_id=n.external_id,
        type=n.type,
        summary=n.summary,
        payload=n.payload,
        occurred_at=n.occurred_at,
        received_at=now,
    )
    s.events[ev.id] = ev  # UNIQUE(source, external_id) backs this up in the database
    handler = HANDLERS.get(n.type)
    if handler is None:
        ev.status = "pending_review"
    else:
        handler(s, ev, now)
    return ev, True


def poll_custodian(s: Store, broker: FakeBroker, account: Account, now: datetime) -> int:
    """Pull new custodian activity since the last poll and ingest it. Returns # new events."""
    activities = broker.activities(account.broker_account_id, now, after=s.cursor(account.id))
    created = sum(ingest(s, to_event(a, account.id), now)[1] for a in activities)
    s.set_cursor(account.id, now)
    return created


def poll_alpaca(s: Store, client: alpaca.AlpacaClient, account: Account, now: datetime) -> int:
    """Look up our pending transfers and open orders at Alpaca and ingest any status change.

    Only things we're waiting on are polled, so a quiet account makes no calls. Each status
    maps to a stable external id, so seeing the same status again is deduped.
    """
    created = 0
    pending = [
        t for t in s.transfers.values()
        if t.account_id == account.id and t.status == "pending" and t.source == alpaca.SOURCE
    ]  # fmt: skip
    if pending:
        theirs = {t["id"]: t for t in client.list_transfers(account.broker_account_id)}
        for t in pending:
            if (data := theirs.get(t.external_id)) and (n := alpaca.transfer_event(data, account.id)):
                created += ingest(s, n, now)[1]
    open_orders = [
        o for o in s.orders.values()
        if o.account_id == account.id and o.status in OPEN_ORDER_STATUSES and o.source == alpaca.SOURCE
    ]  # fmt: skip
    if open_orders:
        # One list call instead of one call per order; an order older than the list's 500 is fetched alone.
        theirs = {o["id"]: o for o in client.list_orders(account.broker_account_id)}
        for o in open_orders:
            assert o.broker_order_id is not None
            data = theirs.get(o.broker_order_id) or client.get_order(account.broker_account_id, o.broker_order_id)
            if n := alpaca.order_event(data, account.id):
                created += ingest(s, n, now)[1]
    return created
