"""SIMULATED custodian. Stands in for the Alpaca Broker API until that integration exists.

It keeps its own books (the custodian's side) in its own `sim_broker_*` tables, separate
from our ledger, so reconciliation compares two genuinely independent records.
Transfers settle and orders fill on a timer; dividends are reported by hand (Alpaca's
sandbox can't produce them).

Swap for a real Alpaca client with the same method names. Mapping activities to our
event type happens here, at the boundary (`to_event`).
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select

from backend.clock import business_date, start_of_business_day
from backend.models import NormalizedEvent, SimActivity, SimPending
from backend.money import ZERO, fmt, round_cash, round_qty
from backend.store import Store

SOURCE = "simulated:alpaca"


class FakeBroker:
    source = SOURCE

    def __init__(
        self, s: Store, price_on: Callable[[str, date], Decimal], settle_seconds: int, fill_seconds: int
    ) -> None:
        self._s = s
        self._price_on = price_on
        self._settle = timedelta(seconds=settle_seconds)
        self._fill = timedelta(seconds=fill_seconds)

    def _id(self, prefix: str) -> str:
        return f"{prefix}_{self._s.next_number('sim'):05d}"

    # ---- requests we send ----------------------------------------------------------

    def create_transfer(
        self, account_id: str, amount: Decimal, at: datetime, settles_at: datetime | None = None
    ) -> dict:
        tid = self._id("trf")
        due = settles_at or at + self._settle
        self._s.add(SimPending(tid, "transfer", account_id, amount, due))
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
        oid = self._id("ord")
        self._s.add(SimPending(oid, "order", account_id, notional, fills_at or at + self._fill, symbol))
        return {"id": oid, "client_order_id": client_order_id, "status": "accepted"}

    # ---- custodian-side events -----------------------------------------------------

    def report_dividend(
        self,
        account_id: str,
        symbol: str,
        ex_date: date,
        pay_date: date,
        per_share: Decimal,
        reported_at: datetime,
        extra_shares: Decimal = ZERO,
    ) -> SimActivity:
        """The custodian pays a dividend on pay_date but only reports it at reported_at.
        `extra_shares`: shares held at the live custodian, which are entitled too."""
        entitled = self._position(account_id, symbol, before=ex_date) + extra_shares
        act = SimActivity(
            id=self._id("div"),
            broker_account_id=account_id,
            type="DIV",
            occurred_at=start_of_business_day(pay_date),
            visible_at=reported_at,
            net_amount=round_cash(entitled * per_share),
            symbol=symbol,
            qty=entitled,
            ex_date=ex_date,
            pay_date=pay_date,
            per_share=per_share,
        )
        self._s.add(act)
        return act

    def _advance(self, now: datetime) -> None:
        """Settle/fill everything that has come due."""
        due = self._s.session.scalars(
            select(SimPending)
            .where(SimPending.due_at <= now)
            .order_by(SimPending.due_at, SimPending.id)
            .with_for_update(skip_locked=True)  # a concurrent request never processes the same item
        ).all()
        for p in due:
            if p.kind == "transfer":
                # Id derived from the transfer: processing it twice would collide on the primary key.
                act = SimActivity(f"act_{p.id}", p.broker_account_id, "CSD", p.due_at, p.due_at, p.amount, ref_id=p.id)
            else:
                assert p.symbol is not None
                price = self._price_on(p.symbol, business_date(p.due_at))
                act = SimActivity(
                    f"act_{p.id}",  # derived from the order, like above
                    p.broker_account_id,
                    "FILL",
                    p.due_at,
                    p.due_at,
                    -p.amount,
                    symbol=p.symbol,
                    qty=round_qty(p.amount / price),
                    price=price,
                    ref_id=p.id,
                )
            self._s.add(act)
            self._s.session.delete(p)
        self._s.session.flush()

    def _all(self, account_id: str) -> list[SimActivity]:
        return list(
            self._s.session.scalars(
                select(SimActivity)
                .where(SimActivity.broker_account_id == account_id)
                .order_by(SimActivity.visible_at, SimActivity.id)
            )
        )

    def _position(self, account_id: str, symbol: str, before: date) -> Decimal:
        return sum(
            (
                a.qty or ZERO
                for a in self._all(account_id)
                if a.type == "FILL" and a.symbol == symbol and business_date(a.occurred_at) < before
            ),
            ZERO,
        )

    # ---- reads (what polling / reconciliation call) --------------------------------

    def activities(self, account_id: str, now: datetime, after: datetime | None = None) -> list[SimActivity]:
        self._advance(now)
        return [a for a in self._all(account_id) if a.visible_at <= now and (after is None or a.visible_at > after)]

    def account_snapshot(self, account_id: str, now: datetime) -> dict:
        """Custodian's own cash and positions (includes activity not yet visible in the feed)."""
        self._advance(now)
        mine = [a for a in self._all(account_id) if a.occurred_at <= now]
        positions: dict[str, Decimal] = {}
        for a in mine:
            if a.type == "FILL" and a.symbol:
                positions[a.symbol] = positions.get(a.symbol, ZERO) + (a.qty or ZERO)
        return {"cash": sum((a.net_amount for a in mine), ZERO), "positions": positions}


def to_event(a: SimActivity, our_account_id: str) -> NormalizedEvent:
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
        assert a.qty is not None and a.price is not None
        return NormalizedEvent(
            account_id=our_account_id,
            source=SOURCE,
            external_id=a.id,
            type="order.filled",
            occurred_at=a.occurred_at,
            summary=f"Buy {a.symbol} {fmt(a.qty)} sh @ ${fmt(a.price)} (${fmt(-a.net_amount)})",
            payload={
                "activity_id": a.id,
                "order_id": a.ref_id or "",
                "symbol": a.symbol or "",
                "qty": fmt(a.qty),
                "price": fmt(a.price),
                "notional": fmt(-a.net_amount),
            },
        )
    assert a.per_share is not None and a.qty is not None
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
            "amount": fmt(a.net_amount),
        },
    )
