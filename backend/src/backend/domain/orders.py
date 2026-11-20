"""Investing in a model portfolio: allocation, cash reservation, fills."""

import hashlib
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from backend.clock import business_date
from backend.domain import ledger
from backend.errors import ApiError
from backend.models import OPEN_ORDER_STATUSES, ExternalEvent, Order
from backend.money import ZERO, ZERO_CASH, D, round_cash
from backend.store import Store

Weights = tuple[tuple[str, Decimal], ...]


@dataclass(frozen=True)
class Model:
    id: str
    name: str
    description: str
    weights: Weights


# Every model holds the same three funds at different weights: they're the ones in the documented
# price table, and keeping each weight at 10% or more keeps every leg of a $10 minimum at least $1.
MODEL_SYMBOLS = ("VTI", "BND", "VXUS")
MODELS = {
    m.id: m
    for m in (
        Model("conservative", "Conservative", "Mostly bonds: smaller swings, lower expected growth.",
              (("VTI", D("0.20")), ("BND", D("0.70")), ("VXUS", D("0.10")))),
        Model("moderate", "Moderate", "More bonds than stocks.",
              (("VTI", D("0.40")), ("BND", D("0.50")), ("VXUS", D("0.10")))),
        Model("balanced", "Balanced", "The classic mix: 60% US stocks, 30% bonds, 10% international.",
              (("VTI", D("0.60")), ("BND", D("0.30")), ("VXUS", D("0.10")))),
        Model("growth", "Growth", "Mostly stocks, some bonds.",
              (("VTI", D("0.65")), ("BND", D("0.15")), ("VXUS", D("0.20")))),
        Model("aggressive", "Aggressive", "Nearly all stocks: the biggest swings, the most expected growth.",
              (("VTI", D("0.70")), ("BND", D("0.10")), ("VXUS", D("0.20")))),
    )
}  # fmt: skip
DEFAULT_MODEL = "balanced"  # the seeded customer's model; the debrief figures depend on it
MIN_ORDER = D("1.00")  # Alpaca rejects notional orders under $1
MIN_INVESTMENT = D("10.00")  # so the smallest (10%) leg is always at least $1
BUY_FILL = "buy_fill"


def model(model_id: str) -> Model:
    if model_id not in MODELS:
        raise ApiError(422, "unknown_model", f"There's no model portfolio called {model_id!r}.")
    return MODELS[model_id]


def allocate(amount: Decimal, weights: Weights = MODELS[DEFAULT_MODEL].weights) -> list[tuple[str, Decimal]]:
    """Split by target weight, half-up to the cent; the largest leg absorbs the remainder
    so the legs always sum exactly to `amount`."""
    if amount < MIN_INVESTMENT:
        raise ApiError(422, "below_minimum", "Minimum investment is $10.00.")
    legs = [(symbol, round_cash(amount * weight)) for symbol, weight in weights]
    largest = max(range(len(legs)), key=lambda i: weights[i][1])
    others = sum((cents for i, (_, cents) in enumerate(legs) if i != largest), ZERO)
    legs[largest] = (legs[largest][0], amount - others)
    if any(cents < MIN_ORDER for _, cents in legs):  # unreachable with weights ≥ 10%; guards edits
        raise ApiError(422, "below_minimum", "Each order must be at least $1.00.")
    return legs


def reserved_cash(s: Store, account_id: str) -> Decimal:
    return sum(
        (o.notional for o in s.orders.values() if o.account_id == account_id and o.status in OPEN_ORDER_STATUSES),
        ZERO_CASH,
    )


def available_cash(s: Store, account_id: str, as_of: date | None = None) -> Decimal:
    return ledger.balance(s, account_id, ledger.CUSTOMER_CASH, ledger.USD, as_of) - reserved_cash(s, account_id)


def client_order_id(account_id: str, idempotency_key: str | None, order_id: str, symbol: str) -> str:
    """The id we give the custodian. Derived from the request's idempotency key when there is one,
    so a retried request reuses it and the custodian can't place the same order twice."""
    if idempotency_key is None:
        return f"co_{order_id.lower()}"
    digest = hashlib.sha256(f"{account_id}:{idempotency_key}".encode()).hexdigest()[:24]
    return f"co_{digest}_{symbol.lower()}"


def create_orders(
    s: Store,
    account_id: str,
    amount: Decimal,
    now: datetime,
    source: str,
    idempotency_key: str | None = None,
    weights: Weights = MODELS[DEFAULT_MODEL].weights,
) -> list[Order]:
    if amount > available_cash(s, account_id):
        raise ApiError(422, "insufficient_cash", "Amount is more than your available cash.")
    orders = []
    for symbol, notional in allocate(amount, weights):
        oid = s.next_id("O")
        o = Order(
            id=oid,
            account_id=account_id,
            client_order_id=client_order_id(account_id, idempotency_key, oid, symbol),
            symbol=symbol,
            notional=notional,
            status="new",
            submitted_at=now,
            source=source,
        )
        s.orders[o.id] = o
        orders.append(o)
    return orders


def mark_submitted(o: Order, broker_order_id: str) -> None:
    o.broker_order_id = broker_order_id
    o.status = "accepted"


def _order_for(s: Store, ev: ExternalEvent) -> Order | None:
    o = next((o for o in s.orders.values() if o.broker_order_id == ev.payload["order_id"]), None)
    if o is None:
        ev.status = "pending_review"  # the custodian knows an order we don't: ops must look
    return o


def _post_fill(s: Store, o: Order, ev: ExternalEvent, now: datetime) -> None:
    """Post what was actually bought: qty and cash as the custodian reports them."""
    qty, price, cash = D(ev.payload["qty"]), D(ev.payload["price"]), D(ev.payload["notional"])
    j = ledger.post_journal(
        s,
        account_id=o.account_id,
        kind=BUY_FILL,
        effective_date=business_date(ev.occurred_at),
        posted_at=now,
        origin_type="order_fill",
        origin_id=o.id,
        created_by="system",
        memo=f"Buy {o.symbol} · {qty} sh @ ${price}",
        entries=[
            (ledger.CUSTOMER_HOLDINGS, o.symbol, qty),
            (ledger.CUSTODIAN_CLEARING, o.symbol, -qty),
            (ledger.CUSTODIAN_CLEARING, ledger.USD, cash),
            (ledger.CUSTOMER_CASH, ledger.USD, -cash),
        ],
        external_ref=ev.payload["activity_id"],
        meta={"event_id": ev.id},
    )
    o.filled_qty, o.filled_avg_price, o.filled_at, o.journal_id = qty, price, ev.occurred_at, j.id
    ev.journal_ids = [j.id]


def on_order_filled(s: Store, ev: ExternalEvent, now: datetime) -> None:
    if (o := _order_for(s, ev)) is None:
        return
    if o.journal_id is not None:  # one fill journal per order: a second fill report needs a human
        ev.status = "pending_review"
        return
    _post_fill(s, o, ev, now)
    o.status = "filled"  # no longer open, so its cash reservation is released
    ev.status = "processed"


def on_order_partially_filled(s: Store, ev: ExternalEvent, now: datetime) -> None:
    """Still open: the full notional stays reserved; the fill is posted when the order closes."""
    if (o := _order_for(s, ev)) is None:
        return
    o.status = "partially_filled"
    ev.status = "processed"


def on_order_closed(s: Store, ev: ExternalEvent, now: datetime) -> None:
    """Canceled / expired / rejected. Posts any partial fill; the rest of the reservation is released."""
    if (o := _order_for(s, ev)) is None:
        return
    if "qty" in ev.payload and o.journal_id is None:
        _post_fill(s, o, ev, now)
    o.status = "rejected" if ev.payload.get("status") == "rejected" else "canceled"
    ev.status = "processed"
