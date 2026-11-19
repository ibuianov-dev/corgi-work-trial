"""Compare our ledger with the custodian's records. Pure: custodian data is passed in."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

from backend.domain import ledger
from backend.domain.orders import MODEL_PORTFOLIO
from backend.money import ZERO, fmt
from backend.store import Store

Status = Literal["matched", "amount_mismatch", "missing_in_ledger", "missing_at_custodian"]


@dataclass
class CustodianActivity:
    id: str
    label: str
    net_amount: Decimal  # effect on custodian cash


@dataclass
class Item:
    key: str
    label: str
    kind: Literal["money", "qty"]
    ledger: Decimal | None
    custodian: Decimal | None
    difference: Decimal
    status: Status
    note: str | None = None


def _status(ours: Decimal | None, theirs: Decimal | None) -> Status:
    if ours is None:
        return "missing_in_ledger"
    if theirs is None:
        return "missing_at_custodian"
    return "matched" if ours == theirs else "amount_mismatch"


def reconcile(
    s: Store,
    account_id: str,
    as_of: date,
    *,
    custodian_cash: Decimal,
    custodian_positions: dict[str, Decimal],
    custodian_activities: list[CustodianActivity],
) -> list[Item]:
    items: list[Item] = []

    # Transactions, matched on the custodian activity id each journal records.
    ours_by_ref: dict[str, Decimal] = {}
    for j in ledger.journals_for(s, account_id, as_of):
        if j.external_ref:
            cash = sum((e.amount for e in j.entries if e.account == ledger.CUSTOMER_CASH), ZERO)
            ours_by_ref[j.external_ref] = ours_by_ref.get(j.external_ref, ZERO) + cash
    activity_items = []
    for a in custodian_activities:
        ours = ours_by_ref.pop(a.id, None)
        activity_items.append(
            Item(a.id, a.label, "money", ours, a.net_amount, a.net_amount - (ours or ZERO), _status(ours, a.net_amount))
        )
    for ref, ours in ours_by_ref.items():
        activity_items.append(Item(ref, f"Ledger entry {ref}", "money", ours, None, -ours, "missing_at_custodian"))

    # Cash.
    our_cash = ledger.balance(s, account_id, ledger.CUSTOMER_CASH, ledger.USD, as_of)
    cash = Item(
        "cash", "Cash", "money", our_cash, custodian_cash, custodian_cash - our_cash, _status(our_cash, custodian_cash)
    )
    unposted = [i for i in activity_items if i.status == "missing_in_ledger"]
    if cash.status != "matched" and unposted:
        explained = sum((i.difference for i in unposted), ZERO)
        ids = ", ".join(i.key for i in unposted)
        cash.note = (
            f"Explained by custodian activity not in our ledger: {ids}."
            if explained == cash.difference
            else f"Custodian activity not in our ledger ({ids}) accounts for ${fmt(explained)} of it."
        )
    items.append(cash)

    # Positions, per ticker.
    ours_pos = ledger.holdings(s, account_id, as_of)
    for symbol in sorted({sym for sym, _ in MODEL_PORTFOLIO} | set(ours_pos) | set(custodian_positions)):
        o, t = ours_pos.get(symbol, ZERO), custodian_positions.get(symbol, ZERO)
        items.append(Item(symbol, f"{symbol} position", "qty", o, t, t - o, "matched" if o == t else "amount_mismatch"))

    return items + activity_items
