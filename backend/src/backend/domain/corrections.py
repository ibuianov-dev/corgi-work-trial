"""Ops corrections: everything ops can do about an event waiting for review, plus journal reversals.

Every action needs a reason, records a Correction (who, when, why, which journals) and, when it
changes a month the customer already has a statement for, creates new statement versions next to
the old ones. Nothing is edited in place: money is fixed with new journals.

  apply             post a reported dividend as reported (amounts agree)
  accept_custodian  the custodian's records win: post its dividend amount, or record a deposit it
                    settled that we don't have (or settled for a different amount)
  dismiss           nothing to post (a duplicate report, an order we already handled, a notice
                    ops checked); the event is closed with the reason
  reverse           undo a wrong journal by appending its negation (from the ledger, no event)
"""

from datetime import datetime
from typing import Literal

from backend.clock import business_date
from backend.domain import dividends, funding, ledger, returns
from backend.errors import ApiError
from backend.models import Correction, ExternalEvent, Transfer
from backend.money import ZERO, D
from backend.store import Store

Action = Literal["apply", "accept_custodian", "dismiss"]


def _transfer_for(s: Store, ev: ExternalEvent) -> Transfer | None:
    return next((t for t in s.transfers.values() if t.external_id == ev.payload.get("transfer_id")), None)


def review_options(s: Store, ev: ExternalEvent) -> tuple[list[Action], str | None]:
    """What ops can do with an event waiting for review, and a plain note on why it's waiting."""
    if ev.status != "pending_review":
        return [], None
    if ev.type == "dividend.reported":
        note = dividends.mismatch_note(s, ev)
        if note:
            return ["accept_custodian", "dismiss"], note
        return ["apply", "dismiss"], "Its ex-date falls in a month the customer already has a statement for."
    if ev.type == "transfer.settled":
        t = _transfer_for(s, ev)
        reported = D(ev.payload["amount"])
        if t is None:
            return ["accept_custodian", "dismiss"], (
                f"The custodian settled a ${reported} deposit we have no record of."
            )
        if t.status == "settled":
            return ["dismiss"], f"Transfer {t.id} was already settled; this looks like a duplicate report."
        if reported != t.amount:
            return ["accept_custodian", "dismiss"], (
                f"Transfer {t.id} asked for ${t.amount} but the custodian settled ${reported}."
            )
    if ev.type.startswith("order."):
        return ["dismiss"], "The custodian reported an order or fill we can't match to one open order."
    if ev.type == "bank.numbers_changed":
        return ["dismiss"], "The bank's account or routing numbers changed. Check the Alpaca bank link, then dismiss."
    return ["dismiss"], None


def _new(s: Store, account_id: str, type_: str, *, actor: str, reason: str, now: datetime, event_id: str | None):
    if not reason.strip():
        raise ApiError(422, "reason_required", "A reason is required.")
    c = Correction(
        id=s.next_id("C"),
        account_id=account_id,
        type=type_,
        created_by=actor,
        created_at=now,
        reason=reason.strip(),
        event_id=event_id,
    )
    s.corrections[c.id] = c
    return c


def resolve(s: Store, event_id: str, action: Action, *, actor: str, reason: str, now: datetime) -> Correction:
    ev = s.events.get(event_id)
    if ev is None:
        raise ApiError(404, "not_found", "Event not found.")
    s.lock_account(ev.account_id)
    s.session.refresh(ev)  # re-read after the lock: a concurrent resolve may have just closed it
    if ev.status != "pending_review":
        raise ApiError(409, "already_processed", "This event was already resolved.")
    allowed, _ = review_options(s, ev)
    if action not in allowed:
        raise ApiError(422, "action_not_allowed", f"'{action}' isn't possible for this event ({', '.join(allowed)}).")
    if not reason.strip():
        raise ApiError(422, "reason_required", "A reason is required.")

    if ev.type == "dividend.reported" and action != "dismiss":
        return dividends.apply_reported_dividend(
            s, event_id, actor=actor, reason=reason, now=now, accept_custodian_amount=action == "accept_custodian"
        )
    if action == "dismiss":
        c = _new(s, ev.account_id, "dismissed", actor=actor, reason=reason, now=now, event_id=ev.id)
        ev.status = "dismissed"
        return c
    return _accept_deposit(s, ev, actor=actor, reason=reason, now=now)


def _accept_deposit(s: Store, ev: ExternalEvent, *, actor: str, reason: str, now: datetime) -> Correction:
    """The custodian's settlement wins: record the transfer if we never had it, then post what it settled."""
    amount = D(ev.payload["amount"])
    if amount <= ZERO:
        raise ApiError(422, "invalid_amount", "The custodian reported a non-positive deposit.")
    t = _transfer_for(s, ev)
    created = t is None
    if t is None:  # e.g. Alpaca accepted it but we crashed before recording it (the orphan transfer)
        t = funding.record_transfer(
            s,
            account_id=ev.account_id,
            external_id=ev.payload["transfer_id"],
            amount=amount,
            initiated_at=ev.occurred_at,
            expected_settlement=ev.occurred_at,
            source=ev.source,
        )
    c = _new(
        s,
        ev.account_id,
        "accepted_deposit" if created else "accepted_deposit_amount",
        actor=actor,
        reason=reason,
        now=now,
        event_id=ev.id,
    )
    j = funding.post_settlement(
        s, t, ev, amount, origin_type="correction", origin_id=c.id, created_by=actor, now=now, reason=c.reason
    )
    c.journal_ids = [j.id]
    c.statement_changes = returns.revise_from(s, ev.account_id, business_date(ev.occurred_at), now, c.id)
    ev.journal_ids, ev.status = [j.id], "processed"
    return c


def reversible(s: Store, journal_id: str) -> bool:
    j = s.journals.get(journal_id)
    if j is None or j.reverses_journal_id is not None:
        return False  # reversing a reversal would just re-post the original: post it again instead
    return not any(r.reverses_journal_id == journal_id for r in s.journals.values())


def reverse(s: Store, journal_id: str, *, actor: str, reason: str, now: datetime) -> Correction:
    """Append the negation of a wrong journal, effective on the original's date, and re-version
    every frozen month from then on. The original row is never touched."""
    original = s.journals.get(journal_id)
    if original is None:
        raise ApiError(404, "not_found", "Journal not found.")
    s.lock_account(original.account_id)
    if original.reverses_journal_id is not None:
        raise ApiError(422, "is_a_reversal", f"{journal_id} is itself a reversal.")
    c = _new(s, original.account_id, "reversal", actor=actor, reason=reason, now=now, event_id=None)
    j = ledger.reverse_journal(s, journal_id, by=actor, reason=c.reason, now=now, origin_id=c.id)
    c.journal_ids = [j.id]
    c.statement_changes = returns.revise_from(s, original.account_id, original.effective_date, now, c.id)
    return c
