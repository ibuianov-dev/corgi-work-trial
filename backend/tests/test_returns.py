from decimal import Decimal as D

from backend.domain import returns
from backend.money import round_ratio


def test_modified_dietz_matches_hand_computation():
    # October (seed.py): BMV 0; $10,000 settled Oct 5 (w=26/31); $2,000 settled Oct 22 (w=9/31); fully
    # invested, so EMV = 24.954212454×295.80 + 49.609763020×73.40 + 19.057729249×63.36 = 12,230.31037477784
    # R = 230.31037477784 / (10,000×26/31 + 2,000×9/31) = 0.025682091...
    r = returns.modified_dietz(
        D("0"), D("12230.31037477784"), [(D("10000.00"), D(26) / D(31)), (D("2000.00"), D(9) / D(31))]
    )
    assert r is not None and round_ratio(r) == D("0.02568209")


def test_a_deposit_is_not_a_gain():
    # $1,000 at the start, $500 deposited mid-month, no market movement → 0% return.
    r = returns.modified_dietz(D("1000"), D("1500"), [(D("500"), D(15) / D(30))])
    assert r == 0


def test_no_money_invested_means_no_return():
    assert returns.modified_dietz(D("0"), D("0"), []) is None


def test_seeded_october_statement(seeded):
    s, _ = seeded
    [v1] = returns.versions(s, "A-1", "2026-10")
    assert v1.return_ratio == D("0.02568209")  # see seed.py; hand-checked
    assert v1.inputs["net_flows"] == "12000.00"
    assert [f["weight"] for f in v1.inputs["flows"]] == ["26/31", "9/31"]
    assert v1.first_viewed_at is not None
