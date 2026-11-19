"""Ingestion: normalize → dedupe on (source, external_id) → dispatch to domain logic.

Runs inside the caller's transaction, so "store event + post journal + update status"
either all happens or none of it does.
"""

from collections.abc import Callable
from datetime import datetime

from backend.domain import dividends, funding, orders
from backend.integrations.fake_broker import FakeBroker, to_event
from backend.models import Account, ExternalEvent, NormalizedEvent
from backend.store import Store

Handler = Callable[[Store, ExternalEvent, datetime], None]
HANDLERS: dict[str, Handler] = {
    "transfer.settled": funding.on_transfer_settled,
    "order.filled": orders.on_order_filled,
    "dividend.reported": dividends.on_dividend_reported,
}


def ingest(s: Store, n: NormalizedEvent, now: datetime) -> tuple[ExternalEvent, bool]:
    """Returns (event, created). A repeat delivery is counted but has no other effect."""
    existing_id = s.event_keys.get((n.source, n.external_id))
    if existing_id:
        existing = s.events[existing_id]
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
    s.events[ev.id] = ev
    s.event_keys[(n.source, n.external_id)] = ev.id
    handler = HANDLERS.get(n.type)
    if handler is None:
        ev.status = "pending_review"
    else:
        handler(s, ev, now)
    return ev, True


def poll_custodian(s: Store, broker: FakeBroker, account: Account, now: datetime) -> int:
    """Pull new custodian activity since the last poll and ingest it. Returns # new events."""
    activities = broker.activities(account.broker_account_id, now, after=s.sync_cursor.get(account.id))
    created = sum(ingest(s, to_event(a, account.id), now)[1] for a in activities)
    s.sync_cursor[account.id] = now
    return created
