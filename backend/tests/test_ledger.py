from datetime import date
from decimal import Decimal as D

import pytest

from backend.domain import ledger
from backend.domain.ledger import UnbalancedJournal, post_journal
from backend.errors import ApiError
from tests.conftest import NOW


def _post(s, entries):
    return post_journal(
        s,
        account_id="A-1",
        kind="test",
        effective_date=date(2026, 10, 1),
        posted_at=NOW,
        origin_type="correction",
        origin_id="test",
        created_by="test",
        memo="test",
        entries=entries,
    )


def test_balanced_journal_is_posted(seeded):
    s, _ = seeded
    j = _post(s, [(ledger.CUSTOMER_CASH, "USD", D("10.00")), (ledger.DEPOSITS, "USD", D("-10.00"))])
    assert j.id in s.journals and ledger.is_zero_sum(j.entries)


def test_unbalanced_usd_is_rejected_and_nothing_is_stored(seeded):
    s, _ = seeded
    before = len(s.journals.values())
    with pytest.raises(UnbalancedJournal):
        _post(s, [(ledger.CUSTOMER_CASH, "USD", D("10.00")), (ledger.DEPOSITS, "USD", D("-9.99"))])
    assert len(s.journals.values()) == before


def test_each_unit_must_balance_separately(seeded):
    """USD balances but the shares don't: shares aren't dollars, so this must fail."""
    s, _ = seeded
    with pytest.raises(UnbalancedJournal):
        _post(
            s,
            [
                (ledger.CUSTOMER_HOLDINGS, "VTI", D("1.5")),
                (ledger.CUSTODIAN_CLEARING, "VTI", D("-1.4")),
                (ledger.CUSTODIAN_CLEARING, "USD", D("100.00")),
                (ledger.CUSTOMER_CASH, "USD", D("-100.00")),
            ],
        )


def test_unrounded_cash_and_unknown_accounts_are_rejected(seeded):
    s, _ = seeded
    with pytest.raises(ApiError):
        _post(s, [(ledger.CUSTOMER_CASH, "USD", D("0.001")), (ledger.DEPOSITS, "USD", D("-0.001"))])
    with pytest.raises(ApiError):
        _post(s, [("fees", "USD", D("1.00")), (ledger.DEPOSITS, "USD", D("-1.00"))])


def test_reversal_appends_a_negated_journal(seeded):
    s, _ = seeded
    j = _post(s, [(ledger.CUSTOMER_CASH, "USD", D("10.00")), (ledger.DEPOSITS, "USD", D("-10.00"))])
    r = ledger.reverse_journal(s, j.id, by="ops@corgi.demo", reason="test", now=NOW)
    assert r.reverses_journal_id == j.id and s.journals[j.id] is j
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("0.00")
    with pytest.raises(ApiError):
        ledger.reverse_journal(s, j.id, by="ops@corgi.demo", reason="again", now=NOW)


def test_seeded_balances_are_derivable_from_entries(seeded):
    s, _ = seeded
    assert all(ledger.is_zero_sum(j.entries) for j in s.journals.values())
    settled = sum(t.amount for t in s.transfers.values() if t.status == "settled")
    assert ledger.contributions(s, "A-1") == settled == D("12000.00")
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("0.00")  # fully invested
    # Every unit nets to zero across the whole ledger.
    totals: dict[str, D] = {}
    for (_, unit), amount in ledger.balances(s, "A-1").items():
        totals[unit] = totals.get(unit, D(0)) + amount
    assert all(v == 0 for v in totals.values())
