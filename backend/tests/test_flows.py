import copy
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D

import pytest

from backend import services
from backend.domain import dividends, ledger, orders, returns
from backend.errors import ApiError
from backend.ingestion import ingest
from backend.integrations.fake_broker import to_event
from tests.conftest import NOW, fund

# ---- ingestion -----------------------------------------------------------------------


def test_duplicate_event_has_a_single_effect(seeded):
    s, c = seeded
    cash_before = ledger.balance(s, "A-1", ledger.CUSTOMER_CASH)
    first = c.sim.activities("brk_demo_0001", NOW)[0]
    ev, created = ingest(s, to_event(first, "A-1"), NOW)
    assert not created and ev.deliveries == 2
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == cash_before


def test_seed_shows_a_redelivered_settlement(seeded):
    s, _ = seeded
    assert [e.deliveries for e in s.events.values()].count(2) == 1


# ---- orders --------------------------------------------------------------------------


@pytest.mark.parametrize("amount", ["10.00", "10.01", "333.33", "1000.01", "9999.99"])
def test_allocation_sums_exactly(amount):
    legs = orders.allocate(D(amount))
    assert sum(cents for _, cents in legs) == D(amount)
    assert all(cents == cents.quantize(D("0.01")) for _, cents in legs)


def test_allocation_minimum():
    with pytest.raises(ApiError):
        orders.allocate(D("9.99"))


def test_invest_reserves_cash_then_fill_releases_it(seeded):
    s, c = seeded
    fund(s, c)
    account = s.accounts["A-1"]
    placed = services.invest(s, c, account, D("1000.00"), NOW)
    assert orders.reserved_cash(s, "A-1") == D("1000.00")
    assert orders.available_cash(s, "A-1") == D("2000.00")
    with pytest.raises(ApiError):
        services.invest(s, c, account, D("2000.01"), NOW)

    services.sync(s, c, NOW + timedelta(seconds=10))
    assert all(o.status == "filled" and o.journal_id for o in placed)
    assert orders.reserved_cash(s, "A-1") == 0
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("2000.00")


def test_deposit_is_pending_until_the_custodian_settles_it(seeded):
    s, c = seeded
    t = services.deposit(s, c, s.accounts["A-1"], D("250.00"), NOW)
    assert t.status == "pending" and ledger.contributions(s, "A-1") == D("12000.00")
    services.sync(s, c, NOW + timedelta(minutes=5))
    assert t.status == "settled" and ledger.contributions(s, "A-1") == D("12250.00")


# ---- the debrief scenario ------------------------------------------------------------


def test_late_dividend_creates_v2_and_preserves_v1(seeded):
    s, _ = seeded
    report = next(e for e in s.events.values() if e.type == "dividend.reported")
    assert report.status == "pending_review"
    v1 = returns.versions(s, "A-1", "2026-10")[0]
    v1_before = (v1.return_ratio, copy.deepcopy(v1.inputs), v1.computed_at, v1.first_viewed_at)

    c = dividends.apply_reported_dividend(s, report.id, actor="ops@corgi.demo", reason="Late BND dividend", now=NOW)

    v1_after, v2 = returns.versions(s, "A-1", "2026-10")
    assert (v1_after.return_ratio, v1_after.inputs, v1_after.computed_at, v1_after.first_viewed_at) == v1_before
    assert v2.return_ratio == D("0.02681616") and v2.supersedes_id == v1.id and v2.correction_id == c.id
    assert v2.inputs["accrued_dividends"] == "10.17"
    assert c.created_by == "ops@corgi.demo" and report.status == "processed"
    ex, paid = (s.journals[j] for j in c.journal_ids)
    assert (ex.effective_date.isoformat(), paid.effective_date.isoformat()) == ("2026-10-30", "2026-11-05")
    assert ex.origin_id == paid.origin_id == c.id and ex.reason == "Late BND dividend"
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("10.17")

    with pytest.raises(ApiError):
        dividends.apply_reported_dividend(s, report.id, actor="ops@corgi.demo", reason="again", now=NOW)


def test_late_dividend_re_versions_later_months_too(seeded):
    s, _ = seeded
    returns.freeze_month(s, "A-1", "2026-11", NOW)  # November frozen too: its BMV includes the accrual
    report = next(e for e in s.events.values() if e.type == "dividend.reported")
    c = dividends.apply_reported_dividend(s, report.id, actor="ops@corgi.demo", reason="Late", now=NOW)
    assert [ch["period"] for ch in c.statement_changes] == ["2026-10", "2026-11"]
    nov = returns.versions(s, "A-1", "2026-11")
    assert D(nov[-1].inputs["bmv"]) == D(nov[0].inputs["bmv"]) + D("10.17")


def test_reconciliation_flags_then_clears_the_dividend(seeded):
    s, c = seeded
    account = s.accounts["A-1"]
    cash = next(i for i in services.reconcile(s, c, account, NOW) if i.key == "cash")
    assert cash.status == "amount_mismatch" and cash.difference == D("10.17") and "div_" in (cash.note or "")

    report = next(e for e in s.events.values() if e.type == "dividend.reported")
    dividends.apply_reported_dividend(s, report.id, actor="ops@corgi.demo", reason="Late", now=NOW)
    assert all(i.status == "matched" for i in services.reconcile(s, c, account, NOW))


def test_evening_pacific_deposit_is_dated_on_the_us_business_day(seeded):
    """8pm Pacific on Nov 18 is already Nov 19 in UTC, but it's a Nov 18 business event."""
    s, c = seeded
    evening_pt = datetime(2026, 11, 19, 4, 0, tzinfo=UTC)  # Nov 18, 8pm PT / 11pm ET
    t = services.deposit(s, c, s.accounts["A-1"], D("100.00"), evening_pt)
    assert t.available_from == date(2026, 11, 18)

    services.sync(s, c, evening_pt + timedelta(minutes=1))
    settled = next(e for e in s.events.values() if e.payload.get("transfer_id") == t.external_id)
    assert s.journals[settled.journal_ids[0]].effective_date == date(2026, 11, 18)


def test_concurrent_polls_post_each_fill_exactly_once():
    """Regression: the UI loads portfolio and orders in parallel; both requests polled the custodian
    and the same fills were posted twice. Each fill must hit the ledger once."""
    import threading

    from backend.runtime import get_custodians, reset
    from backend.store import DB

    reset()
    with DB.tx() as s:
        fund(s, get_custodians(s))
    with DB.tx() as s:
        placed = [o.id for o in services.invest(s, get_custodians(s), s.accounts["A-1"], D("100.00"), NOW)]

    barrier, errors = threading.Barrier(4), []

    def poll() -> None:
        try:
            with DB.tx() as s:
                barrier.wait()
                services.sync(s, get_custodians(s), NOW + timedelta(seconds=10))
        except Exception as e:  # pragma: no cover - surfaced below
            errors.append(e)

    threads = [threading.Thread(target=poll) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors
    with DB.tx() as s:
        fills = [j for j in s.journals.values() if j.kind == "buy_fill" and j.origin_id in placed]
        assert len(fills) == 3
        assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("2900.00")


def test_a_second_fill_report_for_the_same_order_is_not_posted(seeded):
    s, c = seeded
    fund(s, c)
    [o, *_] = services.invest(s, c, s.accounts["A-1"], D("100.00"), NOW)
    services.sync(s, c, NOW + timedelta(seconds=10))
    first = s.events[next(e.id for e in s.events.values() if e.payload.get("order_id") == o.broker_order_id)]
    dup = to_event(c.sim.activities(s.accounts["A-1"].broker_account_id, NOW + timedelta(seconds=10))[-1], "A-1")
    dup.external_id, dup.payload = "another-report", {**first.payload, "activity_id": "another-report"}
    ev, created = ingest(s, dup, NOW + timedelta(seconds=11))
    assert created and ev.status == "pending_review" and not ev.journal_ids
    assert len([j for j in s.journals.values() if j.origin_id == o.id]) == 1
