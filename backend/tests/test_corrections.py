"""Ops corrections beyond the late dividend: accept the custodian's figures, dismiss, reverse a journal,
and import an orphan custodian activity from reconciliation. Every one needs a reason, leaves an
audit record, and re-versions statements it touches without hiding the original."""

import uuid
from datetime import timedelta
from decimal import Decimal as D

import pytest

from backend import services
from backend.domain import corrections, ledger, returns
from backend.domain.valuation import value_account
from backend.errors import ApiError
from backend.ingestion import ingest
from backend.models import NormalizedEvent
from backend.money import round_ratio
from tests.conftest import NOW, login
from tests.test_alpaca import ACCOUNT, TS, live  # noqa: F401  (pytest fixture)

OPS = "ops@corgi.demo"


def pending(s, type_: str):
    return [e for e in s.events.values() if e.status == "pending_review" and e.type == type_]


def custodian_deposit(s, *, transfer_id: str, amount: str, when=NOW - timedelta(days=30)):
    """A settlement the custodian reports that we have no matching transfer for (default: in October)."""
    n = NormalizedEvent(
        "A-1", "alpaca", f"{transfer_id}:COMPLETE", "transfer.settled", when, f"ACH deposit ${amount} settled",
        {"activity_id": transfer_id, "transfer_id": transfer_id, "amount": amount, "status": "COMPLETE"},
    )  # fmt: skip
    ev, created = ingest(s, n, NOW)
    assert created and ev.status == "pending_review"
    return ev


# ---- dividends --------------------------------------------------------------------------


def test_a_disputed_dividend_waits_for_review_instead_of_breaking_the_sync(seeded):
    """Before: a one-cent difference raised inside the background sync, so every page failed."""
    s, c = seeded
    from backend.domain.dividends import expected

    c.sim.report_dividend(
        "brk_demo_0001", "BND", NOW.date() - timedelta(days=8), NOW.date() - timedelta(days=6), D("0.205"),
        reported_at=NOW, extra_shares=D("0.1"),  # custodian counts slightly more shares → more cash
    )  # fmt: skip
    services.sync(s, c, NOW + timedelta(seconds=1))  # must not raise
    [ev] = [e for e in pending(s, "dividend.reported") if e.payload["ex_date"] == "2026-11-10"]
    actions, note = corrections.review_options(s, ev)
    assert actions == ["accept_custodian", "dismiss"] and "custodian reports" in note

    with pytest.raises(ApiError) as e:
        corrections.resolve(s, ev.id, "apply", actor=OPS, reason="looks fine", now=NOW)
    assert e.value.code == "action_not_allowed"

    ours = expected(s, ev)[0]
    cash_before = ledger.balance(s, "A-1", ledger.CUSTOMER_CASH)
    c_ = corrections.resolve(s, ev.id, "accept_custodian", actor=OPS, reason="Custodian counts lots", now=NOW)
    reported = D(ev.payload["amount"])
    assert reported != ours and c_.type == "dividend_custodian_amount" and c_.created_by == OPS
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) - cash_before == reported  # the cash that arrived
    earned = s.journals[c_.journal_ids[0]]
    assert earned.meta["ledger_expected"] == str(ours) and earned.meta["custodian_reported"] == str(reported)
    assert ev.status == "processed" and c_.statement_changes == []  # November isn't frozen


def test_accepting_a_disputed_late_dividend_revises_the_statement(seeded):
    s, c = seeded
    [ev] = pending(s, "dividend.reported")  # the seeded late BND dividend (October is frozen)
    ev.payload = {**ev.payload, "amount": str(D(ev.payload["amount"]) + D("0.01"))}  # custodian rounds up
    actions, _ = corrections.review_options(s, ev)
    assert actions == ["accept_custodian", "dismiss"]
    c_ = corrections.resolve(s, ev.id, "accept_custodian", actor=OPS, reason="Custodian's figure", now=NOW)
    [change] = c_.statement_changes
    assert change["period"] == "2026-10" and change["from_id"].endswith("v1") and change["to_id"].endswith("v2")
    assert len(returns.versions(s, "A-1", "2026-10")) == 2  # v1 still there


# ---- deposits ---------------------------------------------------------------------------


def test_accepting_an_orphan_deposit_records_it_and_revises_october(seeded):
    s, _ = seeded
    ev = custodian_deposit(s, transfer_id="tr-orphan", amount="500.00")
    actions, note = corrections.review_options(s, ev)
    assert actions == ["accept_custodian", "dismiss"] and "no record" in note
    before = ledger.contributions(s, "A-1")

    c_ = corrections.resolve(s, ev.id, "accept_custodian", actor=OPS, reason="Alpaca has it; we crashed", now=NOW)
    assert c_.type == "accepted_deposit" and ledger.contributions(s, "A-1") - before == D("500.00")
    [t] = [t for t in s.transfers.values() if t.external_id == "tr-orphan"]
    assert t.status == "settled" and s.journals[c_.journal_ids[0]].origin_id == c_.id
    assert [ch["period"] for ch in c_.statement_changes] == ["2026-10"]  # a deposit is a flow, not a gain

    with pytest.raises(ApiError) as e:  # resolved once
        corrections.resolve(s, ev.id, "dismiss", actor=OPS, reason="again", now=NOW)
    assert e.value.code == "already_processed"


def test_a_deposit_settled_for_a_different_amount_posts_what_settled(seeded):
    s, c = seeded
    t = services.deposit(s, c, s.accounts["A-1"], D("300.00"), NOW)
    ev = custodian_deposit(s, transfer_id="", amount="299.00", when=NOW)  # transfer_id fixed below
    ev.payload = {**ev.payload, "transfer_id": t.external_id}
    actions, note = corrections.review_options(s, ev)
    assert actions == ["accept_custodian", "dismiss"] and "asked for $300.00" in note
    c_ = corrections.resolve(s, ev.id, "accept_custodian", actor=OPS, reason="Bank sent less", now=NOW)
    j = s.journals[c_.journal_ids[0]]
    assert c_.type == "accepted_deposit_amount" and t.status == "settled"
    assert j.meta["requested"] == "300.00" and j.meta["custodian_settled"] == "299.00"


def test_dismissing_closes_the_event_and_posts_nothing(seeded):
    s, _ = seeded
    ev = custodian_deposit(s, transfer_id="tr-test", amount="1.00")
    journals_before = len(s.journals.values())
    with pytest.raises(ApiError) as e:
        corrections.resolve(s, ev.id, "dismiss", actor=OPS, reason="  ", now=NOW)
    assert e.value.code == "reason_required"
    c_ = corrections.resolve(s, ev.id, "dismiss", actor=OPS, reason="Sandbox test transfer", now=NOW)
    assert (ev.status, c_.type, c_.journal_ids, c_.event_id) == ("dismissed", "dismissed", [], ev.id)
    assert len(s.journals.values()) == journals_before


# ---- reversals --------------------------------------------------------------------------


def test_a_reversed_deposit_is_never_performance(seeded):
    """Invariant 7. Reversing the Oct 22 $2,000 deposit takes the money and the flow out together:
    the investment gain doesn't move, and the return is that same gain over the one deposit left."""
    s, c = seeded
    _, before = returns.compute_month(s, "A-1", "2026-10")
    [dep] = [j for j in s.journals.values() if j.kind == "deposit_settled" and j.effective_date.day == 22]

    corrections.reverse(s, dep.id, actor=OPS, reason="Deposit was never ours", now=NOW)
    v = returns.versions(s, "A-1", "2026-10")[-1]
    after = v.inputs
    assert D(after["gain"]) == before["gain"]  # no gain or loss came from the reversal
    assert D(after["net_flows"]) == before["net_flows"] - D("2000.00")
    assert [f["amount"] for f in after["flows"]] == ["10000.00", "2000.00", "-2000.00"]  # each journal shown
    # By hand: the gain over the Oct 5 $10,000 deposit, weighted (31 − 5) / 31.
    assert v.return_ratio == round_ratio(before["gain"] / (D("10000.00") * D(26) / D(31)))
    assert v.return_ratio == D("0.02746008")  # ≈ 2.75%, not the −19.73% the kind-based filter produced

    # Reconciliation shows the truth: we hold $0 of a deposit the custodian settled.
    [line] = [i for i in services.reconcile(s, c, s.accounts["A-1"], NOW) if i.key == dep.external_ref]
    assert (line.status, line.ledger, line.custodian) == ("amount_mismatch", D("0.00"), D("2000.00"))


def test_reversing_a_late_dividend_puts_the_original_return_back(seeded):
    s, _ = seeded
    [ev] = pending(s, "dividend.reported")
    applied = corrections.resolve(s, ev.id, "apply", actor=OPS, reason="Late BND dividend", now=NOW)
    v1, v2 = returns.versions(s, "A-1", "2026-10")
    assert (v1.return_ratio, v2.return_ratio) == (D("0.02568209"), D("0.02681616"))

    [ex] = [s.journals[i] for i in applied.journal_ids if s.journals[i].kind == "dividend_ex_date"]
    corrections.reverse(s, ex.id, actor=OPS, reason="Dividend was reported in error", now=NOW)
    v3 = returns.versions(s, "A-1", "2026-10")[-1]
    assert v3.version == 3 and v3.return_ratio == v1.return_ratio  # back to 2.57%
    assert D(v3.inputs["accrued_dividends"]) == 0
    assert ledger.balance(s, "A-1", ledger.DIVIDEND_INCOME) == 0


def test_reversing_only_the_payment_makes_the_dividend_owed_again(seeded):
    s, _ = seeded
    [ev] = pending(s, "dividend.reported")
    applied = corrections.resolve(s, ev.id, "apply", actor=OPS, reason="Late BND dividend", now=NOW)
    today = NOW.date()
    before = value_account(s, "A-1", today)
    [paid] = [s.journals[i] for i in applied.journal_ids if s.journals[i].kind == "dividend_paid"]

    corrections.reverse(s, paid.id, actor=OPS, reason="Payment bounced", now=NOW)
    after = value_account(s, "A-1", today)
    amount = D(ev.payload["amount"])
    assert (before.accrued_total, after.accrued_total) == (0, amount)  # earned, not received
    assert before.cash - after.cash == amount and after.total == before.total


def test_reversing_a_journal_appends_its_negation_and_revises_statements(seeded):
    s, _ = seeded
    [deposit_j] = [j for j in s.journals.values() if j.kind == "deposit_settled" and j.effective_date.day == 22]
    before = ledger.contributions(s, "A-1")

    c_ = corrections.reverse(s, deposit_j.id, actor=OPS, reason="Posted to the wrong account", now=NOW)
    [rev] = [s.journals[i] for i in c_.journal_ids]
    assert (c_.type, c_.event_id, rev.reverses_journal_id, rev.origin_id) == ("reversal", None, deposit_j.id, c_.id)
    assert rev.effective_date == deposit_j.effective_date and ledger.is_zero_sum(rev.entries)
    assert before - ledger.contributions(s, "A-1") == D("2000.00")
    assert [ch["period"] for ch in c_.statement_changes] == ["2026-10"]
    assert not corrections.reversible(s, deposit_j.id) and not corrections.reversible(s, rev.id)

    with pytest.raises(ApiError) as e:
        corrections.reverse(s, deposit_j.id, actor=OPS, reason="again", now=NOW)
    assert e.value.code == "already_reversed"
    with pytest.raises(ApiError) as e:
        corrections.reverse(s, rev.id, actor=OPS, reason="undo the undo", now=NOW)
    assert e.value.code == "is_a_reversal"


# ---- reconciliation import --------------------------------------------------------------


def test_an_orphan_alpaca_deposit_can_be_imported_and_then_accepted(live):  # noqa: F811
    s, c, fake, _ = live
    # Alpaca accepted and settled a deposit we never recorded (the known gap).
    fake.transfers["tr-orphan"] = {
        "id": "tr-orphan", "amount": "75.00", "status": "COMPLETE", "direction": "INCOMING",
        "created_at": TS, "updated_at": TS,
    }  # fmt: skip
    items = services.reconcile(s, c, s.accounts["A-1"], NOW)
    assert any(i.key == "tr-orphan" and i.status == "missing_in_ledger" for i in items)

    ev = services.import_custodian_activity(s, c, s.accounts["A-1"], "tr-orphan", NOW)
    again = services.import_custodian_activity(s, c, s.accounts["A-1"], "tr-orphan", NOW)
    assert ev.id == again.id and again.deliveries == 2 and ev.status == "pending_review"

    corrections.resolve(s, ev.id, "accept_custodian", actor=OPS, reason="Orphan transfer", now=NOW)
    items = services.reconcile(s, c, s.accounts["A-1"], NOW)
    assert [i.status for i in items if i.key == "tr-orphan"] == ["matched"]

    with pytest.raises(ApiError) as e:
        services.import_custodian_activity(s, c, s.accounts["A-1"], "tr-nope", NOW)
    assert e.value.code == "activity_not_found"
    assert ACCOUNT == s.accounts["A-1"].broker_account_id


# ---- HTTP -------------------------------------------------------------------------------


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_ops_routes_for_resolving_and_reversing(client):
    login(client, "ops")
    [ev] = [e for e in client.get("/api/ops/events").json() if e["status"] == "pending_review"]
    assert ev["actions"] == ["apply", "dismiss"] and "already has a statement" in ev["review_note"]

    url = f"/api/ops/events/{ev['id']}/resolve"
    assert client.post(url, json={"action": "dismiss", "reason": "x"}).status_code == 400  # no Idempotency-Key
    r = client.post(url, json={"action": "apply", "reason": "Late BND dividend"}, headers=key())
    assert r.status_code == 200 and r.json()["type"] == "late_dividend"
    applied = client.get("/api/ops/statements").json()[0]["versions"][-1]["correction"]
    assert applied["event_id"] == ev["id"] and applied["event_source"] == "simulated:alpaca"

    ledger_ = client.get("/api/ops/ledger").json()
    target = next(j for j in ledger_["journals"] if j["kind"] == "dividend_ex_date")
    assert target["reversible"] and target["reversed_by"] is None
    r = client.post(f"/api/ops/journals/{target['id']}/reverse", json={"reason": "Wrong rate"}, headers=key())
    assert r.status_code == 200 and r.json()["event_id"] is None and r.json()["created_by"] == OPS
    again = next(j for j in client.get("/api/ops/ledger").json()["journals"] if j["id"] == target["id"])
    assert not again["reversible"] and again["reversed_by"] == r.json()["journal_ids"][0]

    corrections_ = client.get("/api/ops/corrections").json()
    assert [c["type"] for c in corrections_][:2] == ["reversal", "late_dividend"]

    # The reversal re-versions October (v3); both statements pages must still load and show it.
    [october] = client.get("/api/ops/statements").json()
    assert [(v["version"], v["return"]) for v in october["versions"]] == [(1, "0.02568209"), (3, "0.02568209")]
    ref = october["versions"][-1]["correction"]
    assert ref["type"] == "reversal" and ref["event_id"] is None and ref["event_source"] is None

    login(client, "customer")
    statements = client.get("/api/statements")
    assert statements.status_code == 200 and statements.json()[0]["versions"][-1]["correction"]["type"] == "reversal"
    assert (
        client.post(f"/api/ops/journals/{target['id']}/reverse", json={"reason": "x"}, headers=key()).status_code == 403
    )
    assert client.post(url, json={"action": "dismiss", "reason": "x"}, headers=key()).status_code == 403


def test_import_needs_the_live_custodian(client):
    login(client, "ops")
    r = client.post("/api/ops/reconciliation/anything/import")
    assert r.status_code == 409 and r.json()["error"]["code"] == "custodian_not_live"
