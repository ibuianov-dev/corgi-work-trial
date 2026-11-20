"""Five model portfolios: same three funds, different weights. Switching changes new investments only."""

from decimal import Decimal as D

import pytest

from backend import services
from backend.domain import orders
from backend.errors import ApiError
from tests.conftest import NOW, fund, login


@pytest.mark.parametrize("model_id", list(orders.MODELS))
def test_every_model_is_a_valid_split(model_id):
    m = orders.MODELS[model_id]
    assert sum(w for _, w in m.weights) == D("1")
    assert tuple(sym for sym, _ in m.weights) == orders.MODEL_SYMBOLS  # only funds in the price table
    assert min(w for _, w in m.weights) >= D("0.10")  # so a $10 minimum gives every leg ≥ $1
    for amount in ("10.00", "10.01", "333.33", "9999.99"):
        legs = orders.allocate(D(amount), m.weights)
        assert sum(cents for _, cents in legs) == D(amount)
        assert all(cents >= orders.MIN_ORDER for _, cents in legs)


def test_there_are_five_and_the_default_is_the_debrief_model():
    assert list(orders.MODELS) == ["conservative", "moderate", "balanced", "growth", "aggressive"]
    assert dict(orders.MODELS[orders.DEFAULT_MODEL].weights) == {"VTI": D("0.60"), "BND": D("0.30"), "VXUS": D("0.10")}


def test_new_investments_follow_the_current_model_without_touching_open_orders(seeded):
    s, c = seeded
    fund(s, c)
    account = s.accounts["A-1"]
    assert account.model_id == "balanced"  # the seeded story (October's figures) is on the default model
    first = {o.symbol: o.notional for o in services.invest(s, c, account, D("100.00"), NOW)}
    assert first == {"VTI": D("60.00"), "BND": D("30.00"), "VXUS": D("10.00")}

    account.model_id = "aggressive"
    second = {o.symbol: o.notional for o in services.invest(s, c, account, D("100.00"), NOW)}
    assert second == {"VTI": D("70.00"), "BND": D("10.00"), "VXUS": D("20.00")}
    assert sorted(o.notional for o in s.orders.values() if o.symbol == "BND" and o.submitted_at == NOW) == [
        D("10.00"),
        D("30.00"),
    ]  # the earlier order kept its split


def test_unknown_model_is_refused():
    with pytest.raises(ApiError) as e:
        orders.model("yolo")
    assert e.value.code == "unknown_model"


def test_customer_lists_and_switches_models_over_http(client):
    login(client, "customer")
    models = client.get("/api/models").json()
    assert [m["name"] for m in models] == ["Conservative", "Moderate", "Balanced", "Growth", "Aggressive"]
    assert client.get("/api/portfolio").json()["model"]["id"] == "balanced"

    r = client.post("/api/portfolio/model", json={"model_id": "conservative"})
    assert r.status_code == 200 and r.json()["name"] == "Conservative"
    p = client.get("/api/portfolio").json()
    assert p["model"]["id"] == "conservative"
    assert {h["symbol"]: h["target_weight"] for h in p["holdings"]} == {"VTI": "0.20", "BND": "0.70", "VXUS": "0.10"}

    bad = client.post("/api/portfolio/model", json={"model_id": "yolo"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unknown_model"

    login(client, "ops")
    assert client.post("/api/portfolio/model", json={"model_id": "growth"}).status_code == 403
