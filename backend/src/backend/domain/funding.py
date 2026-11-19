"""Deposits: pending on the transfer record, posted to the ledger only when settled."""

from datetime import datetime
from decimal import Decimal

from backend.clock import business_date
from backend.domain import ledger
from backend.errors import ApiError
from backend.models import ExternalEvent, Journal, OriginType, Transfer
from backend.money import D
from backend.store import Store

DEPOSIT_SETTLED = "deposit_settled"
MAX_DEPOSIT = D("50000.00")


def validate_deposit(amount: Decimal) -> None:
    if amount > MAX_DEPOSIT:
        raise ApiError(422, "deposit_too_large", "Deposits are limited to $50,000.00 in this demo.")


def check_bank_balance(amount: Decimal, available: Decimal | None) -> None:
    """The bank's real-time available balance (from Plaid) must cover the deposit."""
    if available is not None and amount > available:
        raise ApiError(
            422, "insufficient_bank_funds", f"Your bank shows ${available:,.2f} available, less than this deposit."
        )


def record_transfer(
    s: Store,
    *,
    account_id: str,
    external_id: str,
    amount: Decimal,
    initiated_at: datetime,
    expected_settlement: datetime,
    source: str,
) -> Transfer:
    """A deposit the custodian accepted. Not money the customer can invest yet."""
    t = Transfer(
        id=s.next_id("T"),
        account_id=account_id,
        external_id=external_id,
        amount=amount,
        status="pending",
        initiated_at=initiated_at,
        available_from=business_date(expected_settlement),
        source=source,
    )
    s.transfers[t.id] = t
    return t


def on_transfer_settled(s: Store, ev: ExternalEvent, now: datetime) -> None:
    t = next((t for t in s.transfers.values() if t.external_id == ev.payload["transfer_id"]), None)
    if t is None:
        ev.status = "pending_review"  # custodian knows a transfer we don't: ops must look
        return
    amount = D(ev.payload["amount"])
    if t.status == "settled" or amount != t.amount:  # already settled, or amounts disagree: ops looks
        ev.status = "pending_review"
        return
    j = post_settlement(s, t, ev, amount, origin_type="external_event", origin_id=ev.id, created_by="system", now=now)
    ev.journal_ids = [j.id]
    ev.status = "processed"


def post_settlement(
    s: Store,
    t: Transfer,
    ev: ExternalEvent,
    amount: Decimal,
    *,
    origin_type: OriginType,
    origin_id: str,
    created_by: str,
    now: datetime,
    reason: str | None = None,
) -> Journal:
    """The deposit journal (money becomes the customer's, and investable) + the transfer marked settled."""
    account = s.accounts[t.account_id]
    meta = {"transfer_id": t.id}
    if amount != t.amount:
        meta |= {"requested": str(t.amount), "custodian_settled": str(amount)}
    j = ledger.post_journal(
        s,
        account_id=t.account_id,
        kind=DEPOSIT_SETTLED,
        effective_date=business_date(ev.occurred_at),
        posted_at=now,
        origin_type=origin_type,
        origin_id=origin_id,
        created_by=created_by,
        memo=f"Deposit from {account.bank_label()}",
        entries=[(ledger.CUSTOMER_CASH, ledger.USD, amount), (ledger.DEPOSITS, ledger.USD, -amount)],
        reason=reason,
        external_ref=ev.payload["activity_id"],
        meta=meta,
    )
    t.status = "settled"
    t.settled_at = ev.occurred_at
    return j


def on_transfer_failed(s: Store, ev: ExternalEvent, now: datetime) -> None:
    """Canceled / rejected / returned ACH. Nothing was posted, so nothing to reverse."""
    t = next((t for t in s.transfers.values() if t.external_id == ev.payload["transfer_id"]), None)
    if t is None:
        ev.status = "pending_review"
        return
    t.status = "failed"
    ev.status = "processed"
