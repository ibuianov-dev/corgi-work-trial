from typing import Annotated

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse
from sqlalchemy import select

from backend import services
from backend.api.presenters import statement_out
from backend.api.schemas import (
    CorrectionOut,
    EntryOut,
    EventOut,
    IntegrationLogOut,
    JournalOut,
    LedgerOut,
    ReasonIn,
    ReconciliationOut,
    ReconItemOut,
    StatementOut,
)
from backend.auth import OpsUser
from backend.domain import ledger, returns
from backend.domain.dividends import apply_reported_dividend
from backend.idempotency import require_key, run_once
from backend.models import IntegrationLog
from backend.runtime import get_custodians, now
from backend.store import DB

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/events", response_model=list[EventOut])
def list_events(_: OpsUser) -> list[EventOut]:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        events = sorted(s.events.values(), key=lambda e: (e.received_at, e.id), reverse=True)
        return [EventOut.model_validate(e) for e in events]


@router.post("/events/{event_id}/apply", response_model=CorrectionOut)
def apply_event(
    event_id: str,
    body: ReasonIn,
    user: OpsUser,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Apply a reviewed dividend report as a correction. The actor comes from the JWT.
    Requires an Idempotency-Key: a retried click replays the first result instead of a 409."""
    key = require_key(idempotency_key)
    with DB.tx() as s:
        ev = s.events.get(event_id)
        if ev is not None:
            s.lock_account(ev.account_id)

        def apply() -> CorrectionOut:
            correction = apply_reported_dividend(s, event_id, actor=user.email, reason=body.reason, now=now())
            return CorrectionOut.model_validate(correction)

        return run_once(
            s, user_id=user.id, key=key, endpoint=f"POST /api/ops/events/{event_id}/apply",
            body=body.model_dump(), operation=apply,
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
        services.sync(s, c, t)
        items = []
        for account in s.accounts.values():
            items += services.reconcile(s, c, account, t)
        return ReconciliationOut(as_of=t, items=[ReconItemOut.model_validate(i) for i in items])


@router.get("/ledger", response_model=LedgerOut)
def get_ledger(_: OpsUser) -> LedgerOut:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        balances = []
        for account in s.accounts.values():
            for (acct, unit), amount in sorted(ledger.balances(s, account.id).items()):
                balances.append(EntryOut(account=acct, unit=unit, amount=amount))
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
