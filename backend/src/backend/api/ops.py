from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from backend import services
from backend.api.presenters import statement_out
from backend.api.schemas import (
    CorrectionOut,
    DividendReportIn,
    EntryOut,
    EventOut,
    IntegrationLogOut,
    JournalOut,
    LedgerOut,
    ReasonIn,
    ReconciliationOut,
    ReconItemOut,
    ResolveIn,
    StatementOut,
)
from backend.auth import OpsUser
from backend.clock import business_date
from backend.domain import corrections, ledger, returns
from backend.domain.orders import MODEL_PORTFOLIO
from backend.errors import ApiError
from backend.idempotency import require_key, run_once
from backend.integrations import alpaca
from backend.integrations.custodian import Custodians
from backend.models import Account, IntegrationLog
from backend.money import ZERO, D
from backend.runtime import get_custodians, now
from backend.store import DB

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/events", response_model=list[EventOut])
def list_events(_: OpsUser) -> list[EventOut]:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        events = sorted(s.events.values(), key=lambda e: (e.received_at, e.id), reverse=True)
        return [_event_out(s, e) for e in events]


def _event_out(s, e) -> EventOut:
    actions, note = corrections.review_options(s, e)
    return EventOut.model_validate(e).model_copy(update={"actions": actions, "review_note": note})


@router.post("/events/{event_id}/apply", response_model=CorrectionOut)
def apply_event(
    event_id: str,
    body: ReasonIn,
    user: OpsUser,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Apply a reviewed dividend report as a correction (same as resolve with action "apply")."""
    return _resolve(event_id, ResolveIn(action="apply", reason=body.reason), user, idempotency_key, "apply")


@router.post("/events/{event_id}/resolve", response_model=CorrectionOut)
def resolve_event(
    event_id: str,
    body: ResolveIn,
    user: OpsUser,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Resolve an event waiting for review: apply it, accept the custodian's figures, or dismiss it.
    Always with a reason; the actor comes from the JWT. Requires an Idempotency-Key: a retried
    click replays the first result instead of a 409."""
    return _resolve(event_id, body, user, idempotency_key, "resolve")


def _resolve(event_id: str, body: ResolveIn, user, idempotency_key: str | None, verb: str) -> JSONResponse:
    key = require_key(idempotency_key)
    with DB.tx() as s:
        ev = s.events.get(event_id)
        if ev is not None:
            s.lock_account(ev.account_id)

        def run() -> CorrectionOut:
            c = corrections.resolve(s, event_id, body.action, actor=user.email, reason=body.reason, now=now())
            return CorrectionOut.model_validate(c)

        return run_once(
            s, user_id=user.id, key=key, endpoint=f"POST /api/ops/events/{event_id}/{verb}",
            body=body.model_dump(), operation=run,
        )  # fmt: skip


@router.post("/journals/{journal_id}/reverse", response_model=CorrectionOut)
def reverse_journal(
    journal_id: str,
    body: ReasonIn,
    user: OpsUser,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Undo a wrong journal by appending its negation (never an edit), with a reason. Affected
    statements get a new version next to the old one."""
    key = require_key(idempotency_key)
    with DB.tx() as s:
        j = s.journals.get(journal_id)
        if j is not None:
            s.lock_account(j.account_id)

        def run() -> CorrectionOut:
            c = corrections.reverse(s, journal_id, actor=user.email, reason=body.reason, now=now())
            return CorrectionOut.model_validate(c)

        return run_once(
            s, user_id=user.id, key=key, endpoint=f"POST /api/ops/journals/{journal_id}/reverse",
            body=body.model_dump(), operation=run,
        )  # fmt: skip


@router.get("/corrections", response_model=list[CorrectionOut])
def list_corrections(_: OpsUser) -> list[CorrectionOut]:
    with DB.tx() as s:
        items = sorted(s.corrections.values(), key=lambda c: c.created_at, reverse=True)
        return [CorrectionOut.model_validate(c) for c in items]


@router.get("/reconciliation", response_model=ReconciliationOut)
def get_reconciliation(_: OpsUser) -> ReconciliationOut:
    with DB.tx() as s:
        t = now()
        c = get_custodians(s)
        services.sync(s, c, t, fresh=True)  # compare against what Alpaca says right now
        by_activity = {e.payload.get("activity_id"): e for e in s.events.values() if e.payload.get("activity_id")}
        out = []
        for account in s.accounts.values():
            for i in services.reconcile(s, c, account, t):
                item = ReconItemOut.model_validate(i)
                if i.status == "missing_in_ledger":
                    ev = by_activity.get(i.key)
                    item.event_id = ev.id if ev else None
                    item.importable = ev is None and c.at_alpaca(account) is not None
                out.append(item)
        return ReconciliationOut(as_of=t, items=out)


@router.post("/reconciliation/{activity_id}/import", response_model=EventOut, status_code=201)
def import_activity(activity_id: str, _: OpsUser) -> EventOut:
    """Pull a custodian activity we never received (e.g. an orphan Alpaca deposit) into the event
    feed, where ops resolves it like any other event. Deduped: importing twice changes nothing."""
    with DB.tx() as s:
        t = now()
        c = get_custodians(s)
        account = next(iter(s.accounts.values()))
        ev = services.import_custodian_activity(s, c, account, activity_id, t)
        return _event_out(s, ev)


@router.get("/ledger", response_model=LedgerOut)
def get_ledger(_: OpsUser) -> LedgerOut:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        balances = []
        for account in s.accounts.values():
            for (acct, unit), amount in sorted(ledger.balances(s, account.id).items()):
                balances.append(EntryOut(account=acct, unit=unit, amount=amount))
        reversed_by = {j.reverses_journal_id: j.id for j in s.journals.values() if j.reverses_journal_id}
        journals = [
            JournalOut(
                id=j.id,
                kind=j.kind,
                effective_date=j.effective_date,
                posted_at=j.posted_at,
                origin_type=j.origin_type,
                origin_id=j.origin_id,
                created_by=j.created_by,
                reason=j.reason,
                reverses_journal_id=j.reverses_journal_id,
                reversed_by=reversed_by.get(j.id),
                reversible=j.reverses_journal_id is None and j.id not in reversed_by,
                zero_sum=ledger.is_zero_sum(j.entries),
                entries=[EntryOut.model_validate(e) for e in j.entries],
            )
            for j in reversed(list(s.journals.values()))
        ]
        return LedgerOut(balances=balances, journals=journals)


@router.get("/integration-log", response_model=list[IntegrationLogOut])
def get_integration_log(_: OpsUser, limit: int = Query(200, ge=1, le=1000)) -> list[IntegrationLogOut]:
    """Sanitized external calls, newest first: the sandbox evidence for the submission."""
    with DB.tx() as s:
        rows = s.session.scalars(select(IntegrationLog).order_by(IntegrationLog.id.desc()).limit(limit))
        return [IntegrationLogOut.model_validate(r) for r in rows]


@router.get("/statements", response_model=list[StatementOut])
def list_statements(_: OpsUser) -> list[StatementOut]:
    """Same statements the customer sees (original + latest version, with full inputs), so ops can
    explain a revised return. Viewing as ops doesn't mark anything as seen by the customer."""
    with DB.tx() as s:
        out = []
        for account in s.accounts.values():
            for period in reversed(returns.frozen_periods(s, account.id)):
                out.append(statement_out(s, period, returns.versions(s, account.id, period)))
        return out


def _live_shares_before(c: Custodians, account: Account, symbol: str, ex_date: date) -> Decimal:
    """Shares of `symbol` bought live at Alpaca before the ex-date (they're entitled too)."""
    client = c.at_alpaca(account)
    if client is None:
        return ZERO
    total = ZERO
    for o in client.list_orders(account.broker_account_id):
        filled_at = alpaca.parse_ts(o.get("filled_at"))
        if o.get("symbol") == symbol and filled_at and business_date(filled_at) < ex_date:
            total += D(o.get("filled_qty") or "0")
    return total


@router.post("/custodian/dividends", response_model=EventOut, status_code=201)
def report_dividend(body: DividendReportIn, _: OpsUser) -> EventOut:
    """The custodian reports a dividend (e.g. a late one for a closed month). The Alpaca sandbox can't
    produce dividends, so ops plays the custodian here: this is product input, not a dev tool."""
    symbol = body.symbol.upper()
    if symbol not in {sym for sym, _ in MODEL_PORTFOLIO}:
        raise ApiError(422, "unknown_symbol", f"{symbol} isn't in the model portfolio.")
    if body.pay_date < body.ex_date:
        raise ApiError(422, "invalid_dates", "Pay date must be on or after the ex-date.")
    try:
        rate = D(body.rate_per_share)
    except InvalidOperation:
        raise ApiError(422, "invalid_rate", "Enter the dividend per share, e.g. 0.205.") from None
    if not rate.is_finite() or rate <= 0:
        raise ApiError(422, "invalid_rate", "Dividend per share must be positive.")
    with DB.tx() as s:
        t = now()
        if body.ex_date > business_date(t):
            raise ApiError(422, "future_ex_date", "The ex-date can't be in the future.")
        c = get_custodians(s)
        account = next(iter(s.accounts.values()))
        # A custodian reports a given dividend once; reporting it again here would double-count it.
        if any(
            e.type == "dividend.reported"
            and e.payload.get("symbol") == symbol
            and e.payload.get("ex_date") == str(body.ex_date)
            for e in s.events.values()
        ):
            raise ApiError(
                409, "already_reported", f"A {symbol} dividend with ex-date {body.ex_date} was already reported."
            )
        act = c.sim.report_dividend(  # the Alpaca sandbox can't produce dividends: always simulated
            account.broker_account_id,
            symbol,
            body.ex_date,
            body.pay_date,
            rate,
            t,
            extra_shares=_live_shares_before(c, account, symbol, body.ex_date),
        )
        if act.net_amount <= 0:
            raise ApiError(422, "not_entitled", f"No {symbol} shares were held before {body.ex_date}.")
        services.sync(s, c, t)
        latest = max(s.events.values(), key=lambda e: (e.received_at, e.id))
        return EventOut.model_validate(latest)
