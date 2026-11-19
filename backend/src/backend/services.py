"""Use cases called by routes: the only place (with ingestion) that talks to integrations."""

from datetime import date, datetime
from decimal import Decimal

from backend.clock import business_date
from backend.domain import funding, orders, reconciliation
from backend.domain.reconciliation import CustodianActivity
from backend.ingestion import poll_custodian
from backend.integrations.fake_broker import FakeBroker
from backend.models import Account, Order, Transfer
from backend.money import fmt
from backend.store import Store


def sync(s: Store, broker: FakeBroker, now: datetime) -> None:
    """Poll the custodian for every account (the polling integration, run on read)."""
    for account in s.accounts.values():
        poll_custodian(s, broker, account, now)


def deposit(s: Store, broker: FakeBroker, account: Account, amount: Decimal, now: datetime) -> Transfer:
    funding.validate_deposit(amount)
    resp = broker.create_transfer(account.broker_account_id, amount, now)
    return funding.record_transfer(
        s,
        account_id=account.id,
        external_id=resp["id"],
        amount=amount,
        initiated_at=now,
        expected_settlement=resp["expected_settlement"],
        source=broker.source,
    )


def invest(s: Store, broker: FakeBroker, account: Account, amount: Decimal, now: datetime) -> list[Order]:
    placed = orders.create_orders(s, account.id, amount, now, broker.source)
    for o in placed:
        resp = broker.submit_order(account.broker_account_id, o.symbol, o.notional, o.client_order_id, now)
        orders.mark_submitted(o, resp["id"])
    return placed


_LABELS = {"CSD": "Deposit", "FILL": "Buy", "DIV": "Dividend"}


def _activity_label(kind: str, symbol: str | None, day: date, amount: Decimal) -> str:
    return f"{_LABELS[kind]}{' ' + symbol if symbol else ''} {day} (${fmt(abs(amount))})"


def reconcile(s: Store, broker: FakeBroker, account: Account, now: datetime) -> list[reconciliation.Item]:
    snap = broker.account_snapshot(account.broker_account_id, now)
    acts = [
        CustodianActivity(
            a.id,
            _activity_label(a.type, a.symbol, business_date(a.occurred_at), a.net_amount),
            a.net_amount,
        )
        for a in broker.activities(account.broker_account_id, now)
    ]
    return reconciliation.reconcile(
        s,
        account.id,
        as_of=business_date(now),
        custodian_cash=snap["cash"],
        custodian_positions=snap["positions"],
        custodian_activities=acts,
    )
