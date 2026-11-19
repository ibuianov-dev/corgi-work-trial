"""Live custody logic against an in-memory fake of Alpaca's HTTP API (no network)."""

import itertools
import json
from datetime import timedelta
from decimal import Decimal as D

import httpx
import pytest

from backend import services
from backend.config import Settings
from backend.domain import ledger, orders
from backend.errors import ApiError
from backend.integrations.alpaca import AlpacaClient, parse_ts, sanitize
from backend.integrations.custodian import Custodians
from tests.conftest import NOW, fund

ACCOUNT = "brk_demo_0001"  # the seeded account id; we pretend it's the live Alpaca account
TS = "2026-11-18T15:00:00.123456789Z"


class FakeAlpaca:
    """Just enough of the Broker API: bank links, transfers, orders, account, positions."""

    def __init__(self) -> None:
        self.transfers: dict[str, dict] = {}
        self.orders: dict[str, dict] = {}
        self.cash = D("0")
        self.positions: dict[str, D] = {}
        self._ids = itertools.count(1)
        self.calls: list[str] = []
        self.account_status = "ACTIVE"

    def handler(self, req: httpx.Request) -> httpx.Response:
        path, method = req.url.path, req.method
        self.calls.append(f"{method} {path}")
        body = json.loads(req.content) if req.content else {}
        if path == f"/v1/accounts/{ACCOUNT}":
            return httpx.Response(200, json={"id": ACCOUNT, "status": self.account_status})
        if path.endswith("/ach_relationships"):
            return httpx.Response(200, json=[{"id": "rel-1", "status": "APPROVED", "created_at": TS}])
        if path.endswith("/transfers") and method == "POST":
            tid = f"trf-{next(self._ids)}"
            self.transfers[tid] = {"id": tid, "amount": body["amount"], "status": "QUEUED", "direction": "INCOMING",
                                   "created_at": TS, "updated_at": TS}  # fmt: skip
            return httpx.Response(200, json=self.transfers[tid])
        if path.endswith("/transfers"):
            return httpx.Response(200, json=list(self.transfers.values()))
        if path.endswith("/orders") and method == "POST":
            oid = f"ord-{next(self._ids)}"
            self.orders[oid] = {"id": oid, "symbol": body["symbol"], "notional": body["notional"], "status": "accepted",
                                "filled_qty": "0", "filled_avg_price": None, "filled_at": None,
                                "client_order_id": body["client_order_id"]}  # fmt: skip
            return httpx.Response(200, json=self.orders[oid])
        if "/orders/" in path:
            return httpx.Response(200, json=self.orders[path.rsplit("/", 1)[1]])
        if path.endswith("/orders"):
            return httpx.Response(200, json=list(self.orders.values()))
        if path.endswith("/account"):
            return httpx.Response(200, json={"cash": str(self.cash)})
        if path.endswith("/positions"):
            return httpx.Response(200, json=[{"symbol": k, "qty": str(v)} for k, v in self.positions.items()])
        return httpx.Response(404, json={"message": "not found"})

    # custodian-side state changes
    def complete(self, tid: str) -> None:
        self.transfers[tid]["status"] = "COMPLETE"
        self.cash += D(self.transfers[tid]["amount"])

    def fill(self, oid: str, qty: str, price: str, status: str = "filled") -> None:
        o = self.orders[oid]
        o.update(status=status, filled_qty=qty, filled_avg_price=price, filled_at=TS)
        self.cash -= (D(qty) * D(price)).quantize(D("0.01"))
        self.positions[o["symbol"]] = self.positions.get(o["symbol"], D(0)) + D(qty)


@pytest.fixture
def live(seeded):
    s, c = seeded
    fund(s, c)  # ledger cash for the order tests (the seeded story ends at $0)
    fake, log = FakeAlpaca(), []
    client = AlpacaClient(
        "key", "secret", "https://broker-api.sandbox.alpaca.markets",
        log=lambda *call: log.append(call), transport=httpx.MockTransport(fake.handler),
    )  # fmt: skip
    s.accounts["A-1"].bank.funding = "alpaca_test_bank"  # customer chose live funding
    s.accounts["A-1"].live_since = None  # the fake dates everything Nov 18, before the fixture's wall-clock reset
    return s, Custodians(sim=c.sim, alpaca=client, live_account_id=ACCOUNT), fake, log


def test_live_deposit_settles_only_when_alpaca_completes_it(live):
    s, c, fake, _ = live
    account = s.accounts["A-1"]
    t = services.deposit(s, c, account, D("250.00"), NOW)
    assert t.source == "alpaca" and t.status == "pending" and t.external_id in fake.transfers

    services.sync(s, c, NOW)  # still QUEUED at Alpaca
    assert t.status == "pending" and ledger.contributions(s, "A-1") == D("15000.00")

    fake.complete(t.external_id)
    services.sync(s, c, NOW + timedelta(minutes=1))
    services.sync(s, c, NOW + timedelta(minutes=2))  # polling the same state again changes nothing
    assert t.status == "settled" and ledger.contributions(s, "A-1") == D("15250.00")
    [j] = [j for j in s.journals.values() if j.external_ref == t.external_id]
    assert j.kind == "deposit_settled" and s.events[j.origin_id].source == "alpaca"


def test_failed_transfer_is_marked_and_posts_nothing(live):
    s, c, fake, _ = live
    t = services.deposit(s, c, s.accounts["A-1"], D("75.00"), NOW)
    fake.transfers[t.external_id]["status"] = "RETURNED"
    services.sync(s, c, NOW + timedelta(minutes=1))
    assert t.status == "failed" and ledger.contributions(s, "A-1") == D("15000.00")


def test_live_orders_fill_partial_cancel_and_reject(live):
    s, c, fake, _ = live
    fake.cash = D("100.00")  # live orders can only spend what Alpaca holds
    placed = {o.symbol: o for o in services.invest(s, c, s.accounts["A-1"], D("100.00"), NOW)}
    assert all(o.source == "alpaca" and o.status == "accepted" for o in placed.values())
    assert orders.reserved_cash(s, "A-1") == D("100.00")

    fake.fill(placed["VTI"].broker_order_id, "0.199966668", "300.05")  # costs 59.9999997… → $60.00
    fake.fill(placed["BND"].broker_order_id, "0.1", "73.50", status="canceled")  # partial, then canceled
    fake.orders[placed["VXUS"].broker_order_id]["status"] = "rejected"
    services.sync(s, c, NOW + timedelta(minutes=1))

    vti, bnd, vxus = placed["VTI"], placed["BND"], placed["VXUS"]
    assert (vti.status, bnd.status, vxus.status) == ("filled", "canceled", "rejected")
    assert ledger.holdings(s, "A-1")["VTI"] == D("24.954212454") + D("0.199966668")
    assert ledger.holdings(s, "A-1")["BND"] == D("49.609763020") + D("0.1")
    assert vxus.journal_id is None
    assert orders.reserved_cash(s, "A-1") == 0  # every reservation released
    assert ledger.balance(s, "A-1", ledger.CUSTOMER_CASH) == D("3000.00") - D("60.00") - D("7.35")


def test_reconciliation_matches_live_alpaca_records(live):
    s, c, fake, _ = live
    account = s.accounts["A-1"]
    t = services.deposit(s, c, account, D("200.00"), NOW)
    fake.complete(t.external_id)
    vti = next(o for o in services.invest(s, c, account, D("10.00"), NOW) if o.symbol == "VTI")
    services.sync(s, c, NOW + timedelta(seconds=30))
    fake.fill(vti.broker_order_id, "0.02", "300.00")  # $6.00; the other two legs stay open
    services.sync(s, c, NOW + timedelta(minutes=1))

    assert vti.broker_order_id is not None
    items = {i.key: i for i in services.reconcile(s, c, account, NOW + timedelta(minutes=1))}
    assert items[t.external_id].status == "matched" and "Alpaca" in items[t.external_id].label
    assert items[vti.broker_order_id].status == "matched"
    assert items["VTI"].status == "matched"
    # Only the seeded late dividend (simulated, not yet applied) is unexplained.
    assert items["cash"].difference == D("10.17")


def test_reconciliation_ignores_alpaca_activity_from_before_a_reset(live):
    s, c, fake, _ = live
    account = s.accounts["A-1"]
    # The reused sandbox account still lists a deposit and a buy from a run that a reset swept out.
    fake.transfers["trf-old"] = {"id": "trf-old", "amount": "160", "status": "COMPLETE", "direction": "INCOMING",
                                 "created_at": "2026-11-18T08:23Z", "updated_at": "2026-11-18T08:30Z"}  # fmt: skip
    fake.orders["ord-old"] = {"id": "ord-old", "symbol": "VTI", "notional": "12", "status": "filled",
                              "filled_qty": "0.04", "filled_avg_price": "300.00", "filled_at": "2026-11-18T08:31:00Z",
                              "created_at": "2026-11-18T08:30:00Z"}  # fmt: skip
    account.live_since = parse_ts("2026-11-18T09:00:00Z")
    t = services.deposit(s, c, account, D("200.00"), NOW)  # this run: the fake stamps it 15:00
    fake.complete(t.external_id)
    services.sync(s, c, NOW + timedelta(minutes=1))
    items = {i.key: i for i in services.reconcile(s, c, account, NOW + timedelta(minutes=1))}
    assert items[t.external_id].status == "matched" and not {"trf-old", "ord-old"} & items.keys()

    account.live_since = None  # without the cutoff, both look like activity missing from our ledger
    items = {i.key: i for i in services.reconcile(s, c, account, NOW + timedelta(minutes=1))}
    assert items["trf-old"].status == items["ord-old"].status == "missing_in_ledger"


def test_integration_log_masks_personal_data(live):
    _, c, _, log = live
    c.alpaca.list_transfers(ACCOUNT)
    assert log and log[-1][:3] == ("GET", f"/v1/accounts/{ACCOUNT}/transfers", 200)
    masked = sanitize({"identity": {"given_name": "Alex", "tax_id": "666-55-4321"}, "status": "ACTIVE"})
    assert masked == {"identity": {"given_name": "***", "tax_id": "***"}, "status": "ACTIVE"}


def test_alpaca_errors_become_api_errors_and_are_logged(live):
    from backend.errors import ApiError

    _, c, _, log = live
    with pytest.raises(ApiError) as e:
        c.alpaca._call("GET", "/v1/nope")
    assert e.value.status == 502 and log[-1][2] == 404


def test_production_alpaca_is_refused():
    with pytest.raises(ValueError):
        AlpacaClient("k", "s", "https://broker-api.alpaca.markets")
    with pytest.raises(ValueError):
        Settings(alpaca_base_url="https://broker-api.alpaca.markets")


def test_live_orders_can_only_spend_cash_held_at_alpaca(live):
    s, c, fake, _ = live
    fake.cash = D("50.00")
    with pytest.raises(ApiError) as e:  # ledger shows $3,000 available, but that's simulated cash
        services.invest(s, c, s.accounts["A-1"], D("60.00"), NOW)
    assert e.value.code == "insufficient_live_cash"
    services.invest(s, c, s.accounts["A-1"], D("50.00"), NOW)
    with pytest.raises(ApiError):  # the open $50 is reserved against Alpaca's cash too
        services.invest(s, c, s.accounts["A-1"], D("10.00"), NOW)


def test_simulated_funding_keeps_new_money_off_alpaca(live):
    s, c, fake, _ = live
    services.use_simulated_bank(s, s.accounts["A-1"], NOW)
    t = services.deposit(s, c, s.accounts["A-1"], D("40.00"), NOW)
    [o, *_] = services.invest(s, c, s.accounts["A-1"], D("10.00"), NOW)
    assert t.source == o.source == "simulated:alpaca" and not fake.transfers and not fake.orders
    assert s.accounts["A-1"].bank.source == "simulated:plaid"


def test_alpaca_is_polled_at_most_once_per_interval(live):
    s, c, fake, _ = live
    t = services.deposit(s, c, s.accounts["A-1"], D("50.00"), NOW)
    transfer_polls = lambda: sum(call == f"GET /v1/accounts/{ACCOUNT}/transfers" for call in fake.calls)  # noqa: E731

    services.sync(s, c, NOW)
    services.sync(s, c, NOW + timedelta(seconds=1))  # a page refreshing several queries at once
    services.sync(s, c, NOW + timedelta(seconds=4))
    assert transfer_polls() == 1

    fake.complete(t.external_id)
    services.sync(s, c, NOW + timedelta(seconds=4), fresh=True)  # invest and reconciliation don't wait
    assert transfer_polls() == 2 and t.status == "settled"


def test_open_orders_are_polled_with_one_call(live):
    s, c, fake, _ = live
    fake.cash = D("100.00")
    placed = services.invest(s, c, s.accounts["A-1"], D("100.00"), NOW)
    assert len(placed) == 3
    before = len(fake.calls)
    services.sync(s, c, NOW + timedelta(minutes=1))
    order_calls = [call for call in fake.calls[before:] if "/orders" in call]
    assert order_calls == [f"GET /v1/trading/accounts/{ACCOUNT}/orders"]


def test_an_order_missing_from_the_list_is_fetched_alone(live):
    s, c, fake, _ = live
    fake.cash = D("100.00")
    vti = next(o for o in services.invest(s, c, s.accounts["A-1"], D("100.00"), NOW) if o.symbol == "VTI")
    fake.fill(vti.broker_order_id, "0.2", "300.00")
    hidden = fake.orders.pop(vti.broker_order_id)  # older than the list's 500
    real_handler = fake.handler

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith(f"/orders/{vti.broker_order_id}"):
            fake.calls.append(f"{req.method} {req.url.path}")
            return httpx.Response(200, json=hidden)
        return real_handler(req)

    c.alpaca._http._transport = httpx.MockTransport(handler)
    services.sync(s, c, NOW + timedelta(minutes=1))
    assert vti.status == "filled"
