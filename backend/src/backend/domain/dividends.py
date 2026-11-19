"""Dividends: income on the ex-date, cash on the pay date.

A dividend whose ex-date falls in a month the customer already has a statement for
cannot be posted silently: it waits for ops review, and applying it is a correction
that re-versions the affected statements.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

from backend.domain import ledger, returns
from backend.domain.valuation import DIVIDEND_EX, DIVIDEND_PAID
from backend.errors import ApiError
from backend.models import Correction, ExternalEvent, Journal, OriginType
from backend.money import ZERO, D, round_cash
from backend.store import Store


def _ex_date(ev: ExternalEvent) -> date:
    return date.fromisoformat(ev.payload["ex_date"])


def needs_review(s: Store, ev: ExternalEvent) -> bool:
    period = returns.period_of(_ex_date(ev))
    return any(p >= period for p in returns.frozen_periods(s, ev.account_id))


def expected(s: Store, ev: ExternalEvent) -> tuple[Decimal, Decimal, Decimal]:
    """What our ledger says the dividend should be: (amount, shares entitled, rate per share).
    Entitlement = shares held at the end of the day before the ex-date."""
    symbol, rate = ev.payload["symbol"], D(ev.payload["rate_per_share"])
    shares = ledger.holdings(s, ev.account_id, _ex_date(ev) - timedelta(days=1)).get(symbol, ZERO)
    return round_cash(shares * rate), shares, rate


def mismatch_note(s: Store, ev: ExternalEvent) -> str | None:
    amount, shares, rate = expected(s, ev)
    reported = D(ev.payload["amount"])
    if amount == reported:
        return None
    return f"Ledger expects ${amount} ({shares} sh × ${rate}) but the custodian reports ${reported}."


def on_dividend_reported(s: Store, ev: ExternalEvent, now: datetime) -> None:
    # A frozen month needs a correction; a disputed amount needs a human. Never raise here: this
    # runs inside the background sync, and an error would break every page that syncs.
    if needs_review(s, ev) or mismatch_note(s, ev):
        ev.status = "pending_review"
        return
    journals = post_dividend(
        s, ev, origin_type="external_event", origin_id=ev.id, created_by="system", reason=None, now=now
    )
    ev.journal_ids = [j.id for j in journals]
    ev.status = "processed"


def post_dividend(
    s: Store,
    ev: ExternalEvent,
    *,
    origin_type: OriginType,
    origin_id: str,
    created_by: str,
    reason: str | None,
    now: datetime,
    accept_custodian_amount: bool = False,
) -> list[Journal]:
    """Post the dividend: income on the ex-date, cash on the pay date. If our amount and the
    custodian's differ, refuse unless ops accepts the custodian's (the cash that actually moves);
    both amounts are then kept on the journals."""
    p = ev.payload
    symbol, ex, pay = p["symbol"], _ex_date(ev), date.fromisoformat(p["pay_date"])
    ours, shares, rate = expected(s, ev)
    reported = D(p["amount"])
    if ours != reported and not accept_custodian_amount:
        raise ApiError(422, "dividend_amount_mismatch", str(mismatch_note(s, ev)))
    amount = reported if accept_custodian_amount else ours
    if amount <= ZERO:
        raise ApiError(422, "not_entitled", f"No {symbol} shares were held before the ex-date {ex}.")
    meta = {
        "dividend_key": ev.id,
        "symbol": symbol,
        "ex_date": ex.isoformat(),
        "pay_date": pay.isoformat(),
        "shares": str(shares),
        "rate": str(rate),
    }
    if ours != reported:
        meta |= {"ledger_expected": str(ours), "custodian_reported": str(reported), "amount_basis": "custodian"}

    def post(kind: str, effective: date, memo: str, entries: list[tuple[str, str, Decimal]], ref: str | None = None):
        return ledger.post_journal(
            s,
            account_id=ev.account_id,
            kind=kind,
            effective_date=effective,
            posted_at=now,
            origin_type=origin_type,
            origin_id=origin_id,
            created_by=created_by,
            memo=memo,
            entries=entries,
            reason=reason,
            external_ref=ref,
            meta=meta,
        )

    earned = post(
        DIVIDEND_EX,
        ex,
        f"Dividend earned · {symbol} {shares} sh × ${rate}"
        + (f" · custodian's amount ${amount} (ledger expected ${ours})" if ours != reported else ""),
        [(ledger.CUSTODIAN_CLEARING, ledger.USD, amount), (ledger.DIVIDEND_INCOME, ledger.USD, -amount)],
    )
    paid = post(
        DIVIDEND_PAID,
        pay,
        f"Dividend paid · {symbol}",
        [(ledger.CUSTOMER_CASH, ledger.USD, amount), (ledger.CUSTODIAN_CLEARING, ledger.USD, -amount)],
        ref=p.get("activity_id"),
    )
    return [earned, paid]


def apply_reported_dividend(
    s: Store, event_id: str, *, actor: str, reason: str, now: datetime, accept_custodian_amount: bool = False
) -> Correction:
    ev = s.events.get(event_id)
    if ev is None or ev.type != "dividend.reported":
        raise ApiError(404, "not_found", "Dividend report not found.")
    s.lock_account(ev.account_id)
    s.session.refresh(ev)  # re-read after the lock: a concurrent apply may have just processed it
    if ev.status != "pending_review":
        raise ApiError(409, "already_processed", "This report was already applied.")
    if not reason.strip():
        raise ApiError(422, "reason_required", "A reason is required.")

    correction = Correction(
        id=s.next_id("C"),
        account_id=ev.account_id,
        type="dividend_custodian_amount" if accept_custodian_amount else "late_dividend",
        event_id=ev.id,
        created_by=actor,
        created_at=now,
        reason=reason.strip(),
    )
    s.corrections[correction.id] = correction
    journals = post_dividend(
        s,
        ev,
        origin_type="correction",
        origin_id=correction.id,
        created_by=actor,
        reason=correction.reason,
        now=now,
        accept_custodian_amount=accept_custodian_amount,
    )
    correction.journal_ids = [j.id for j in journals]
    correction.statement_changes = returns.revise_from(s, ev.account_id, _ex_date(ev), now, correction.id)
    ev.journal_ids = correction.journal_ids
    ev.status = "processed"
    return correction
