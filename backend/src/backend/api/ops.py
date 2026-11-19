from fastapi import APIRouter

from backend import services
from backend.api.schemas import (
    CorrectionOut,
    EntryOut,
    EventOut,
    JournalOut,
    LedgerOut,
    ReasonIn,
    ReconciliationOut,
    ReconItemOut,
)
from backend.auth import OpsUser
from backend.domain import ledger
from backend.domain.dividends import apply_reported_dividend
from backend.runtime import get_broker, now
from backend.store import DB

router = APIRouter(prefix="/api/ops", tags=["ops"])


@router.get("/events", response_model=list[EventOut])
def list_events(_: OpsUser) -> list[EventOut]:
    with DB.tx() as s:
        services.sync(s, get_broker(s), now())
        events = sorted(s.events.values(), key=lambda e: (e.received_at, e.id), reverse=True)
        return [EventOut.model_validate(e) for e in events]


@router.post("/events/{event_id}/apply", response_model=CorrectionOut)
def apply_event(event_id: str, body: ReasonIn, user: OpsUser) -> CorrectionOut:
    """Apply a reviewed dividend report as a correction. The actor comes from the JWT."""
    with DB.tx() as s:
        correction = apply_reported_dividend(s, event_id, actor=user.email, reason=body.reason, now=now())
        return CorrectionOut.model_validate(correction)


@router.get("/corrections", response_model=list[CorrectionOut])
def list_corrections(_: OpsUser) -> list[CorrectionOut]:
    with DB.tx() as s:
        items = sorted(s.corrections.values(), key=lambda c: c.created_at, reverse=True)
        return [CorrectionOut.model_validate(c) for c in items]


@router.get("/reconciliation", response_model=ReconciliationOut)
def get_reconciliation(_: OpsUser) -> ReconciliationOut:
    with DB.tx() as s:
        t = now()
        broker = get_broker(s)
        services.sync(s, broker, t)
        items = []
        for account in s.accounts.values():
            items += services.reconcile(s, broker, account, t)
        return ReconciliationOut(as_of=t, items=[ReconItemOut.model_validate(i) for i in items])


@router.get("/ledger", response_model=LedgerOut)
def get_ledger(_: OpsUser) -> LedgerOut:
    with DB.tx() as s:
        services.sync(s, get_broker(s), now())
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
