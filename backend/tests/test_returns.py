from decimal import Decimal as D

from backend.domain import returns
from backend.money import round_ratio


def test_modified_dietz_matches_hand_computation():
    # October: BMV 0; $10,000 settled Oct 5 (w=26/31); $2,000 settled Oct 22 (w=9/31).
    # EMV = 3,000 cash + 18.75×295.80 + 37.241379310×73.40 + 14.285714286×63.36 = 12,184.91009851496
    # R = 184.91009851496 / (10,000×26/31 + 2,000×9/31) = 0.0206194714...
    r = returns.modified_dietz(
        D("0"), D("12184.91009851496"), [(D("10000.00"), D(26) / D(31)), (D("2000.00"), D(9) / D(31))]
    )
    assert round_ratio(r) == D("0.02061947")


def test_a_deposit_is_not_a_gain():
    # $1,000 at the start, $500 deposited mid-month, no market movement → 0% return.
    r = returns.modified_dietz(D("1000"), D("1500"), [(D("500"), D(15) / D(30))])
    assert r == 0


def test_no_money_invested_means_no_return():
    assert returns.modified_dietz(D("0"), D("0"), []) is None


def test_seeded_october_statement(seeded):
    s, _ = seeded
    [v1] = returns.versions(s, "A-1", "2026-10")
    assert v1.return_ratio == D("0.02061947")
    assert v1.inputs["net_flows"] == D("12000.00")
    assert [f["weight"] for f in v1.inputs["flows"]] == ["26/31", "9/31"]
    assert v1.first_viewed_at is not None
