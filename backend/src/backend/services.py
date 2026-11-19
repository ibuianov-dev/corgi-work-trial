"""Use cases called by routes: the only place (with ingestion) that talks to integrations.

Each use case picks the custodian for the account: Alpaca when the account is live there,
otherwise the simulated custodian.
"""

from datetime import date, datetime
from decimal import Decimal

from backend.clock import business_date
from backend.domain import funding, orders, reconciliation
from backend.domain.reconciliation import CustodianActivity
from backend.ingestion import poll_alpaca, poll_custodian
from backend.integrations import alpaca
from backend.integrations.custodian import Custodians
from backend.models import Account, Order, Transfer
from backend.money import ZERO, D
from backend.store import Store


def sync(s: Store, c: Custodians, now: datetime) -> None:
    """Poll the custodians for every account (the polling integration, run on read)."""
    for account in s.accounts.values():
        poll_custodian(s, c.sim, account, now)  # seeded history + simulated dividends
        if client := c.live(account):
            poll_alpaca(s, client, account, now)


def deposit(s: Store, c: Custodians, account: Account, amount: Decimal, now: datetime) -> Transfer:
    funding.validate_deposit(amount)
    if client := c.live(account):
        bank = client.active_ach_relationship(account.broker_account_id)
        resp = client.create_transfer(account.broker_account_id, amount, bank["id"])
        external_id, expected, source = resp["id"], now, alpaca.SOURCE  # sandbox ACH settles within minutes
    else:
        resp = c.sim.create_transfer(account.broker_account_id, amount, now)
        external_id, expected, source = resp["id"], resp["expected_settlement"], c.sim.source
    return funding.record_transfer(
        s,
        account_id=account.id,
        external_id=external_id,
        amount=amount,
        initiated_at=now,
        expected_settlement=expected,
        source=source,
    )


def invest(s: Store, c: Custodians, account: Account, amount: Decimal, now: datetime) -> list[Order]:
    client = c.live(account)
    placed = orders.create_orders(s, account.id, amount, now, client.source if client else c.sim.source)
    for o in placed:
        if client:
            resp = client.submit_order(account.broker_account_id, o.symbol, o.notional, o.client_order_id)
        else:
            resp = c.sim.submit_order(account.broker_account_id, o.symbol, o.notional, o.client_order_id, now)
        orders.mark_submitted(o, resp["id"])
    return placed


_LABELS = {"CSD": "Deposit", "FILL": "Buy", "DIV": "Dividend"}


def _label(kind: str, symbol: str | None, day: date | None, amount: Decimal, where: str) -> str:
    parts = [kind, symbol, str(day) if day else None, f"(${abs(amount):,.2f})", f"· {where}"]  # display only
    return " ".join(p for p in parts if p)


def reconcile(s: Store, c: Custodians, account: Account, now: datetime) -> list[reconciliation.Item]:
    """Our ledger vs the custodians' own records. With Alpaca live, the custodian side is the
    simulated history plus Alpaca's real cash, positions, completed transfers and fills."""
    snap = c.sim.account_snapshot(account.broker_account_id, now)
    cash, positions = snap["cash"], dict(snap["positions"])
    acts = [
        CustodianActivity(
            a.id,
            _label(_LABELS[a.type], a.symbol, business_date(a.occurred_at), a.net_amount, "simulated"),
            a.net_amount,
        )
        for a in c.sim.activities(account.broker_account_id, now)
    ]

    if client := c.live(account):
        aid = account.broker_account_id
        cash += D(client.trading_account(aid)["cash"])
        for p in client.positions(aid):
            positions[p["symbol"]] = positions.get(p["symbol"], ZERO) + D(p["qty"])
        for t in client.list_transfers(aid):
            if t.get("status") == "COMPLETE" and t.get("direction") == "INCOMING":
                day = alpaca.parse_ts(t.get("updated_at"))
                amount = D(t["amount"])
                label = _label("Deposit", None, day and business_date(day), amount, "Alpaca")
                acts.append(CustodianActivity(t["id"], label, amount))
        for o in client.list_orders(aid):
            if D(o.get("filled_qty") or "0") > 0:
                day = alpaca.parse_ts(o.get("filled_at"))
                cost = alpaca.fill_cost(o)
                label = _label("Buy", o["symbol"], day and business_date(day), cost, "Alpaca")
                acts.append(CustodianActivity(o["id"], label, -cost))

    return reconciliation.reconcile(
        s,
        account.id,
        as_of=business_date(now),
        custodian_cash=cash,
        custodian_positions=positions,
        custodian_activities=acts,
    )
