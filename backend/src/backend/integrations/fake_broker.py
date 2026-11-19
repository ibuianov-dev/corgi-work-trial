"""SIMULATED custodian. Stands in for the Alpaca Broker API until that integration exists.

It keeps its own books (the custodian's side), independent of our ledger, so
reconciliation compares two genuinely separate records. Transfers settle and orders
fill on a timer; dividends are reported by hand (Alpaca's sandbox can't produce them).

Swap for a real Alpaca client with the same method names. Normalizing activities to
our event type happens here, at the boundary (`to_event`).
"""

import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Literal

from backend.models import NormalizedEvent
from backend.money import ZERO, fmt, round_cash, round_qty

SOURCE = "simulated:alpaca"
ActivityType = Literal["CSD", "FILL", "DIV"]  # cash deposit, order fill, dividend


@dataclass
class Activity:
    id: str
    account_id: str  # broker account id
    type: ActivityType
    occurred_at: datetime  # when it happened at the custodian
    visible_at: datetime  # when it shows up in the activities feed (late reports!)
    net_amount: Decimal  # effect on custodian cash
    symbol: str | None = None
    qty: Decimal | None = None
    price: Decimal | None = None
    ref_id: str | None = None  # transfer id or order id
    ex_date: date | None = None
    pay_date: date | None = None
    per_share: Decimal | None = None


@dataclass
class _Pending:
    kind: Literal["transfer", "order"]
    id: str
    account_id: str
    amount: Decimal
    due_at: datetime
    symbol: str | None = None


class FakeBroker:
    source = SOURCE

    def __init__(self, price_on: Callable[[str, date], Decimal], settle_seconds: int, fill_seconds: int) -> None:
        self._price_on = price_on
        self._settle = timedelta(seconds=settle_seconds)
        self._fill = timedelta(seconds=fill_seconds)
        self._lock = threading.RLock()
        self._pending: list[_Pending] = []
        self._activities: list[Activity] = []
        self._n = 0

    def _id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}_{self._n:05d}"

    # ---- requests we send ----------------------------------------------------------

    def create_transfer(
        self, account_id: str, amount: Decimal, at: datetime, settles_at: datetime | None = None
    ) -> dict:
        with self._lock:
            tid = self._id("trf")
            due = settles_at or at + self._settle
            self._pending.append(_Pending("transfer", tid, account_id, amount, due))
            return {"id": tid, "status": "QUEUED", "expected_settlement": due}

    def submit_order(
        self,
        account_id: str,
        symbol: str,
        notional: Decimal,
        client_order_id: str,
        at: datetime,
        fills_at: datetime | None = None,
    ) -> dict:
        with self._lock:
            oid = self._id("ord")
            self._pending.append(_Pending("order", oid, account_id, notional, fills_at or at + self._fill, symbol))
            return {"id": oid, "client_order_id": client_order_id, "status": "accepted"}

    # ---- custodian-side events -----------------------------------------------------

    def report_dividend(
        self, account_id: str, symbol: str, ex_date: date, pay_date: date, per_share: Decimal, reported_at: datetime
    ) -> Activity:
        """The custodian pays a dividend on pay_date but only reports it at reported_at."""
        with self._lock:
            entitled = self._position(account_id, symbol, before=ex_date)
            act = Activity(
                id=self._id("div"),
                account_id=account_id,
                type="DIV",
                occurred_at=datetime.combine(pay_date, datetime.min.time(), tzinfo=reported_at.tzinfo),
                visible_at=reported_at,
                net_amount=round_cash(entitled * per_share),
                symbol=symbol,
                qty=entitled,
                ex_date=ex_date,
                pay_date=pay_date,
                per_share=per_share,
            )
            self._activities.append(act)
            return act

    def _advance(self, now: datetime) -> None:
        due = [p for p in self._pending if p.due_at <= now]
        self._pending = [p for p in self._pending if p.due_at > now]
        for p in sorted(due, key=lambda p: p.due_at):
            if p.kind == "transfer":
                self._activities.append(
                    Activity(self._id("act"), p.account_id, "CSD", p.due_at, p.due_at, p.amount, ref_id=p.id)
                )
            else:
                price = self._price_on(p.symbol, p.due_at.date())  # type: ignore[arg-type]
                self._activities.append(
                    Activity(
                        self._id("act"),
                        p.account_id,
                        "FILL",
                        p.due_at,
                        p.due_at,
                        -p.amount,
                        symbol=p.symbol,
                        qty=round_qty(p.amount / price),
                        price=price,
                        ref_id=p.id,
                    )
                )

    def _position(self, account_id: str, symbol: str, before: date) -> Decimal:
        return sum(
            (
                a.qty or ZERO
                for a in self._activities
                if a.account_id == account_id
                and a.type == "FILL"
                and a.symbol == symbol
                and a.occurred_at.date() < before
            ),
            ZERO,
        )

    # ---- reads (what polling / reconciliation call) --------------------------------

    def activities(self, account_id: str, now: datetime, after: datetime | None = None) -> list[Activity]:
        with self._lock:
            self._advance(now)
            return [
                a
                for a in self._activities
                if a.account_id == account_id and a.visible_at <= now and (after is None or a.visible_at > after)
            ]

    def account_snapshot(self, account_id: str, now: datetime) -> dict:
        """Custodian's own cash and positions (includes activity not yet visible in the feed)."""
        with self._lock:
            self._advance(now)
            mine = [a for a in self._activities if a.account_id == account_id and a.occurred_at <= now]
            positions: dict[str, Decimal] = {}
            for a in mine:
                if a.type == "FILL" and a.symbol:
                    positions[a.symbol] = positions.get(a.symbol, ZERO) + (a.qty or ZERO)
            return {"cash": sum((a.net_amount for a in mine), ZERO), "positions": positions}


def to_event(a: Activity, our_account_id: str) -> NormalizedEvent:
    """Map a custodian activity to our own event type."""
    if a.type == "CSD":
        return NormalizedEvent(
            account_id=our_account_id,
            source=SOURCE,
            external_id=a.id,
            type="transfer.settled",
            occurred_at=a.occurred_at,
            summary=f"ACH deposit ${fmt(a.net_amount)} settled",
            payload={"activity_id": a.id, "transfer_id": a.ref_id or "", "amount": fmt(a.net_amount)},
        )
    if a.type == "FILL":
        return NormalizedEvent(
            account_id=our_account_id,
            source=SOURCE,
            external_id=a.id,
            type="order.filled",
            occurred_at=a.occurred_at,
            summary=f"Buy {a.symbol} {fmt(a.qty)} sh @ ${fmt(a.price)} (${fmt(-a.net_amount)})",  # type: ignore[arg-type]
            payload={
                "activity_id": a.id,
                "order_id": a.ref_id or "",
                "symbol": a.symbol or "",
                "qty": fmt(a.qty),
                "price": fmt(a.price),
                "notional": fmt(-a.net_amount),  # type: ignore[arg-type]
            },
        )
    return NormalizedEvent(
        account_id=our_account_id,
        source=SOURCE,
        external_id=a.id,
        type="dividend.reported",
        occurred_at=a.occurred_at,
        summary=f"Dividend {a.symbol}: ex-date {a.ex_date}, paid {a.pay_date}, ${fmt(a.net_amount)}",
        payload={
            "activity_id": a.id,
            "symbol": a.symbol or "",
            "ex_date": str(a.ex_date),
            "pay_date": str(a.pay_date),
            "rate_per_share": fmt(a.per_share),
            "shares_on_ex_date": fmt(a.qty),
            "amount": fmt(a.net_amount),  # type: ignore[arg-type]
        },
    )
