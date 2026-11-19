"""The database is the last line of defense: these hold even if application code is wrong."""

from datetime import date
from decimal import Decimal as D

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from backend.domain import dividends
from backend.errors import ApiError
from backend.models import Correction, ExternalEvent
from backend.store import DB
from tests.conftest import NOW


def _raw(sql: str, **params) -> None:
    with DB.tx() as s:
        s.session.execute(text(sql), params)


def test_duplicate_source_external_id_is_rejected_by_the_database(seeded):
    s, _ = seeded
    e = s.events["E-1"]
    with pytest.raises(IntegrityError):
        _raw(
            "insert into external_events (id, account_id, source, external_id, type, summary, payload, "
            "occurred_at, received_at, status, deliveries, journal_ids) values "
            "('E-X', 'A-1', :src, :ext, 't', 's', '{}', now(), now(), 'received', 1, '{}')",
            src=e.source,
            ext=e.external_id,
        )


def test_usd_entries_must_be_whole_cents(seeded):
    with pytest.raises(IntegrityError):
        _raw(
            "insert into ledger_entries (journal_id, account, unit, amount) values ('J-1001', 'deposits', 'USD', 0.001)"
        )


def test_unknown_ledger_account_is_rejected(seeded):
    with pytest.raises(IntegrityError):
        _raw("insert into ledger_entries (journal_id, account, unit, amount) values ('J-1001', 'fees', 'USD', 1)")


def test_failed_request_rolls_back_everything(seeded):
    """A dividend whose amount doesn't match fails after the correction row was created:
    the whole transaction, correction included, must disappear."""
    s, _ = seeded
    report = next(e for e in s.events.values() if e.type == "dividend.reported")
    report_id = report.id
    s.session.commit()  # make the seeded state durable, then try a bad apply in its own transaction

    with pytest.raises(ApiError), DB.tx() as tx:
        ev = tx.events[report_id]
        ev.payload = {**ev.payload, "amount": "9.99"}  # custodian says 9.99; ledger expects 10.17
        dividends.apply_reported_dividend(tx, report_id, actor="ops@corgi.demo", reason="test", now=NOW)

    with DB.tx() as check:
        assert check.session.scalar(select(func.count()).select_from(Correction)) == 0
        assert check.events[report_id].status == "pending_review"
        assert check.events[report_id].payload["amount"] == "10.17"
        assert check.session.get(ExternalEvent, report_id) is not None


def test_numeric_round_trip_is_exact(seeded):
    s, _ = seeded
    j = s.journals["J-1003"]  # Oct 6 BND buy: 41.379310345 shares
    shares = next(e.amount for e in j.entries if e.unit == "BND" and e.amount > 0)
    assert shares == D("41.379310345")
    assert s.statements["ST-A-1-2026-10-v1"].return_ratio == D("0.02568209")
    assert date.fromisoformat(s.statements["ST-A-1-2026-10-v1"].inputs["emv_date"]) == date(2026, 10, 31)
