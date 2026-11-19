"""Domain records → response schemas, for views that need more than one record."""

from backend.api.schemas import (
    CorrectionRefOut,
    StatementInputsOut,
    StatementOut,
    StatementVersionOut,
    TransactionKind,
    TransactionOut,
)
from backend.clock import business_date
from backend.domain import funding, ledger, orders, returns
from backend.domain.valuation import DIVIDEND_EX, DIVIDEND_PAID
from backend.models import Account, Journal, StatementVersion
from backend.money import ZERO
from backend.store import Store

_KIND: dict[str, tuple[TransactionKind, str]] = {
    funding.DEPOSIT_SETTLED: ("deposit", "settled"),
    orders.BUY_FILL: ("buy", "filled"),
    DIVIDEND_EX: ("dividend_earned", "earned"),
    DIVIDEND_PAID: ("dividend_paid", "paid"),
}


def journal_source(s: Store, j: Journal) -> str:
    """Where the money movement came from: the external event behind the journal."""
    if j.origin_type == "external_event":
        return s.events[j.origin_id].source
    if j.origin_type == "correction" and j.origin_id in s.corrections:
        return s.events[s.corrections[j.origin_id].event_id].source
    if j.origin_type == "order_fill":
        return s.orders[j.origin_id].source
    return "internal"


def transactions_out(s: Store, account: Account) -> list[TransactionOut]:
    rows = []
    for j in ledger.journals_for(s, account.id):
        kind, status = _KIND.get(j.kind, ("correction", "posted"))
        cash = sum((e.amount for e in j.entries if e.account == ledger.CUSTOMER_CASH), ZERO)
        memo = j.memo + (f" (paid {j.meta['pay_date']})" if j.kind == DIVIDEND_EX else "")
        rows.append(
            TransactionOut(
                id=j.id,
                date=j.effective_date,
                kind=kind,
                description=memo,
                amount=cash,
                status=status,
                journal_id=j.id,
                source=journal_source(s, j),
            )
        )
    for t in s.transfers.values():
        if t.account_id == account.id and t.status in ("pending", "failed"):
            rows.append(
                TransactionOut(
                    id=t.id,
                    date=business_date(t.initiated_at),
                    kind="deposit",
                    description=f"Deposit from {account.bank_label()}",
                    amount=t.amount,
                    status=t.status,
                    available_from=t.available_from if t.status == "pending" else None,
                    journal_id=None,
                    source=t.source,
                )
            )
    return sorted(rows, key=lambda r: (r.date, r.id), reverse=True)


def _version_out(s: Store, v: StatementVersion) -> StatementVersionOut:
    correction = None
    if v.correction_id:
        c = s.corrections[v.correction_id]
        correction = CorrectionRefOut(
            id=c.id,
            type=c.type,
            event_id=c.event_id,
            event_source=s.events[c.event_id].source if c.event_id else None,
            created_by=c.created_by,
            created_at=c.created_at,
            reason=c.reason,
        )
    return StatementVersionOut(
        id=v.id,
        version=v.version,
        return_=v.return_ratio,
        computed_at=v.computed_at,
        first_viewed_at=v.first_viewed_at,
        supersedes_id=v.supersedes_id,
        correction=correction,
        inputs=StatementInputsOut.model_validate(v.inputs),
    )


def statement_out(s: Store, period: str, versions: list[StatementVersion]) -> StatementOut:
    """Always the first version (what the customer saw) and the latest one, never hidden."""
    shown = versions if len(versions) <= 2 else [versions[0], versions[-1]]
    return StatementOut(period=period, label=returns.period_label(period), versions=[_version_out(s, v) for v in shown])
