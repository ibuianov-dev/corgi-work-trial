"""Double-entry, append-only ledger. Every balance in the app is a sum over these entries."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal

from backend.errors import ApiError
from backend.models import Entry, Journal, OriginType
from backend.money import CENT, ZERO, ZERO_CASH, D
from backend.store import Store

CUSTOMER_CASH = "customer_cash"
CUSTOMER_HOLDINGS = "customer_holdings"
CUSTODIAN_CLEARING = "custodian_clearing"
DIVIDEND_INCOME = "dividend_income"
DEPOSITS = "deposits"
LEDGER_ACCOUNTS = {CUSTOMER_CASH, CUSTOMER_HOLDINGS, CUSTODIAN_CLEARING, DIVIDEND_INCOME, DEPOSITS}
USD = "USD"


class UnbalancedJournal(ApiError):
    def __init__(self, unit: str, total: Decimal) -> None:
        super().__init__(500, "unbalanced_journal", f"Journal does not sum to zero for {unit} (off by {total}).")


def unit_totals(entries: list[Entry]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for e in entries:
        totals[e.unit] += e.amount
    return dict(totals)


def is_zero_sum(entries: list[Entry]) -> bool:
    return all(t == ZERO for t in unit_totals(entries).values())


def post_journal(
    s: Store,
    *,
    account_id: str,
    kind: str,
    effective_date: date,
    posted_at: datetime,
    origin_type: OriginType,
    origin_id: str,
    created_by: str,
    memo: str,
    entries: list[tuple[str, str, Decimal]],
    reason: str | None = None,
    reverses_journal_id: str | None = None,
    external_ref: str | None = None,
    meta: dict[str, str] | None = None,
) -> Journal:
    """The only way to write to the ledger. Validates before anything is stored."""
    if not entries:
        raise ApiError(500, "empty_journal", "A journal needs entries.")
    rows: list[Entry] = []
    for account, unit, amount in entries:
        amount = D(amount)
        if account not in LEDGER_ACCOUNTS:
            raise ApiError(500, "unknown_ledger_account", f"Unknown ledger account {account}.")
        if amount == ZERO:
            continue
        if unit == USD and amount != amount.quantize(CENT):
            raise ApiError(500, "unrounded_cash", f"Cash entry {amount} is not rounded to the cent.")
        rows.append(Entry(account, unit, amount))
    for unit, total in unit_totals(rows).items():
        if total != ZERO:
            raise UnbalancedJournal(unit, total)

    journal = Journal(
        id=s.next_id("J", start=1001),
        account_id=account_id,
        kind=kind,
        effective_date=effective_date,
        posted_at=posted_at,
        origin_type=origin_type,
        origin_id=origin_id,
        created_by=created_by,
        memo=memo,
        entries=rows,
        reason=reason,
        reverses_journal_id=reverses_journal_id,
        external_ref=external_ref,
        meta=meta or {},
    )
    s.journals[journal.id] = journal
    return journal


def reverse_journal(
    s: Store, journal_id: str, *, by: str, reason: str, now: datetime, origin_id: str | None = None
) -> Journal:
    """Undo a wrong journal by appending its negation. The original row is never touched.
    `origin_id`: the correction that ordered it (defaults to the reversed journal)."""
    original = s.journals[journal_id]
    if any(j.reverses_journal_id == journal_id for j in s.journals.values()):
        raise ApiError(409, "already_reversed", f"{journal_id} was already reversed.")
    return post_journal(
        s,
        account_id=original.account_id,
        kind=f"reversal:{original.kind}",
        effective_date=original.effective_date,
        posted_at=now,
        origin_type="correction",
        origin_id=origin_id or journal_id,
        created_by=by,
        memo=f"Reversal of {journal_id}",
        entries=[(e.account, e.unit, -e.amount) for e in original.entries],
        reason=reason,
        reverses_journal_id=journal_id,
        # Same custodian activity: reconciliation then nets the two, so a reversed deposit shows
        # as "we have $0, the custodian has $X" instead of a match.
        external_ref=original.external_ref,
    )


def journals_for(s: Store, account_id: str, as_of: date | None = None) -> list[Journal]:
    return [
        j for j in s.journals.values() if j.account_id == account_id and (as_of is None or j.effective_date <= as_of)
    ]


def balances(s: Store, account_id: str, as_of: date | None = None) -> dict[tuple[str, str], Decimal]:
    """Sum of entries per (ledger account, unit), counting journals effective on or before as_of."""
    out: dict[tuple[str, str], Decimal] = defaultdict(lambda: ZERO)
    for j in journals_for(s, account_id, as_of):
        for e in j.entries:
            out[(e.account, e.unit)] += e.amount
    return dict(out)


def balance(s: Store, account_id: str, account: str, unit: str = USD, as_of: date | None = None) -> Decimal:
    return balances(s, account_id, as_of).get((account, unit), ZERO_CASH if unit == USD else ZERO)


def holdings(s: Store, account_id: str, as_of: date | None = None) -> dict[str, Decimal]:
    """Shares held per ticker (non-zero only)."""
    return {
        unit: amount
        for (account, unit), amount in balances(s, account_id, as_of).items()
        if account == CUSTOMER_HOLDINGS and amount != ZERO
    }


def contributions(s: Store, account_id: str, as_of: date | None = None) -> Decimal:
    """Settled deposits = the (credit) balance of the deposits account, sign flipped."""
    return -balance(s, account_id, DEPOSITS, USD, as_of)
