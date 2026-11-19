"""Monthly Modified Dietz returns and versioned, frozen statements.

R = (EMV - BMV - CF) / (BMV + Σ wᵢ·CFᵢ)
Convention: a deposit is available at the end of its settlement day, so
wᵢ = (days_in_month - settlement_day) / days_in_month.
"""

import calendar
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from backend.domain import ledger
from backend.domain.valuation import Valuation, value_account
from backend.models import StatementVersion
from backend.money import ZERO, jsonable, round_ratio
from backend.store import Store


def month_bounds(period: str) -> tuple[date, date, int]:
    year, month = (int(x) for x in period.split("-"))
    days = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, days), days


def period_of(d: date) -> str:
    return f"{d.year:04d}-{d.month:02d}"


def period_label(period: str) -> str:
    first, _, _ = month_bounds(period)
    return first.strftime("%B %Y")


def modified_dietz(bmv: Decimal, emv: Decimal, flows: list[tuple[Decimal, Decimal]]) -> Decimal | None:
    """flows = [(amount, weight)]. Full precision; None when nothing was invested."""
    cf = sum((a for a, _ in flows), ZERO)
    denominator = bmv + sum((a * w for a, w in flows), ZERO)
    if denominator == ZERO:
        return None
    return (emv - bmv - cf) / denominator


def _snapshot_valuation(v: Valuation) -> dict[str, Any]:
    return {
        "cash": v.cash,
        "holdings": [
            {"symbol": h.symbol, "quantity": h.quantity, "price": h.price.close, "value": h.value} for h in v.holdings
        ],
        "market_value": v.market_value,
        "dividends": [
            {
                "symbol": a.symbol,
                "ex_date": a.ex_date,
                "pay_date": a.pay_date,
                "amount": a.amount,
                "journal_id": a.journal_id,
            }
            for a in v.accrued
        ],
        "accrued_dividends": v.accrued_total,
    }


def compute_month(s: Store, account_id: str, period: str) -> tuple[Decimal | None, dict[str, Any]]:
    """Return (ratio rounded for storage, inputs snapshot) from the ledger as it is now."""
    first, last, days = month_bounds(period)
    bmv_date = first - timedelta(days=1)
    bmv = value_account(s, account_id, bmv_date).total
    end = value_account(s, account_id, last)

    # External flows are entries in the `deposits` account, whatever journal they're in: a
    # settlement, a correction that records one, or a reversal that takes one back. Picking
    # journals by kind would miss a reversal and turn a reversed deposit into an investment loss.
    flows = []
    for j in ledger.journals_for(s, account_id, last):
        if j.effective_date < first:
            continue
        credited = sum((e.amount for e in j.entries if e.account == ledger.DEPOSITS and e.unit == ledger.USD), ZERO)
        if credited == ZERO:
            continue
        amount = -credited  # money in credits `deposits`; a reversal debits it back
        weight = Decimal(days - j.effective_date.day) / Decimal(days)
        flows.append(
            {
                "date": j.effective_date.isoformat(),
                "amount": amount,
                "weight": f"{days - j.effective_date.day}/{days}",
                "weight_ratio": weight,
                "weighted": amount * weight,
                "journal_id": j.id,
            }
        )
    net_flows = sum((f["amount"] for f in flows), ZERO)
    denominator = bmv + sum((f["weighted"] for f in flows), ZERO)
    ratio = modified_dietz(bmv, end.total, [(f["amount"], f["weight_ratio"]) for f in flows])

    inputs = {
        "days_in_month": days,
        "bmv": bmv,
        "bmv_date": bmv_date.isoformat(),
        "emv_date": last.isoformat(),
        **_snapshot_valuation(end),
        "emv": end.total,
        "flows": flows,
        "net_flows": net_flows,
        "denominator": denominator,
        "gain": end.total - bmv - net_flows,
        "journal_ids": [j.id for j in ledger.journals_for(s, account_id, last)],
    }
    return (round_ratio(ratio) if ratio is not None else None), inputs


def versions(s: Store, account_id: str, period: str) -> list[StatementVersion]:
    return sorted(
        (v for v in s.statements.values() if v.account_id == account_id and v.period == period),
        key=lambda v: v.version,
    )


def frozen_periods(s: Store, account_id: str) -> list[str]:
    return sorted({v.period for v in s.statements.values() if v.account_id == account_id})


def freeze_month(
    s: Store, account_id: str, period: str, now: datetime, correction_id: str | None = None
) -> StatementVersion:
    """Compute and store a new immutable version. Earlier versions are never modified."""
    previous = versions(s, account_id, period)
    ratio, inputs = compute_month(s, account_id, period)
    number = len(previous) + 1
    v = StatementVersion(
        id=f"ST-{account_id}-{period}-v{number}",
        account_id=account_id,
        period=period,
        version=number,
        return_ratio=ratio,
        inputs=jsonable(inputs),
        computed_at=now,
        supersedes_id=previous[-1].id if previous else None,
        correction_id=correction_id,
    )
    s.statements[v.id] = v
    return v


def revise_from(s: Store, account_id: str, from_date: date, now: datetime, correction_id: str) -> list[dict[str, Any]]:
    """Re-version every frozen month from `from_date`'s month onward (later BMVs change too)."""
    changes = []
    for period in frozen_periods(s, account_id):
        if period < period_of(from_date):
            continue
        before = versions(s, account_id, period)[-1]
        after = freeze_month(s, account_id, period, now, correction_id)
        changes.append(
            jsonable(
                {
                    "period": period,
                    "from_id": before.id,
                    "to_id": after.id,
                    "from_return": before.return_ratio,
                    "to_return": after.return_ratio,
                }
            )
        )
    return changes
