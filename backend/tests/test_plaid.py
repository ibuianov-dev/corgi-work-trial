"""Plaid linking, funding and balance checks against in-memory fakes of Plaid and Alpaca."""

import json
from decimal import Decimal as D

import httpx
import pytest

from backend import services
from backend.api.schemas import BankLinkOut
from backend.errors import ApiError
from backend.integrations.alpaca import AlpacaClient
from backend.integrations.custodian import Custodians
from backend.integrations.plaid import PlaidClient
from tests.conftest import NOW
from tests.test_alpaca import ACCOUNT, FakeAlpaca


class FakeAlpacaBanks(FakeAlpaca):
    """FakeAlpaca plus real ACH relationship rules: one active at a time, delete to replace."""

    def __init__(self, accept_processor_token: bool = True) -> None:
        super().__init__()
        self.accept_processor_token = accept_processor_token
        self.relationships = [{"id": "rel-test", "status": "APPROVED", "nickname": "Demo Checking", "created_at": "1"}]

    def handler(self, req: httpx.Request) -> httpx.Response:
        if "/ach_relationships" not in req.url.path:
            return super().handler(req)
        self.calls.append(f"{req.method} {req.url.path}")
        if req.method == "GET":
            return httpx.Response(200, json=self.relationships)
        if req.method == "DELETE":
            rid = req.url.path.rsplit("/", 1)[1]
            next(r for r in self.relationships if r["id"] == rid)["status"] = "CANCELED"
            return httpx.Response(204)
        body = json.loads(req.content)
        if any(r["status"] == "APPROVED" for r in self.relationships):
            return httpx.Response(409, json={"message": "only one active ach relationship allowed"})
        if "processor_token" in body and not self.accept_processor_token:
            return httpx.Response(422, json={"message": "invalid processor token"})
        rel = {"id": f"rel-{len(self.relationships)}", "status": "APPROVED", "created_at": str(len(self.relationships))}
        rel["nickname"] = "plaid" if "processor_token" in body else body.get("nickname")
        self.relationships.append(rel)
        return httpx.Response(200, json=rel)


class FakePlaid:
    def __init__(self, available: str = "100", processor_ok: bool = True) -> None:
        self.available, self.processor_ok, self.calls = available, processor_ok, []

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.calls.append(path)
        responses = {
            "/link/token/create": {"link_token": "link-sandbox-abc", "expiration": "2026-11-18T16:00:00Z"},
            "/item/public_token/exchange": {"access_token": "access-sandbox-secret", "item_id": "item-1"},
            "/item/get": {"item": {"institution_id": "ins_109508"}},
            "/institutions/get_by_id": {"institution": {"name": "First Platypus Bank"}},
            "/accounts/get": {
                "accounts": [
                    {
                        "account_id": "acc-chk",
                        "name": "Plaid Checking",
                        "mask": "0000",
                        "type": "depository",
                        "subtype": "checking",
                    }
                ]
            },  # fmt: skip
            "/accounts/balance/get": {"accounts": [{"balances": {"available": json.loads(self.available)}}]},
            "/processor/token/create": {"processor_token": "processor-sandbox-secret"},
        }
        if path == "/processor/token/create" and not self.processor_ok:
            return httpx.Response(400, json={"error_code": "INVALID_PROCESSOR", "error_message": "not enabled"})
        return httpx.Response(200, json=responses[path])


@pytest.fixture
def banks(seeded):
    s, c = seeded
    alpaca_fake, plaid_fake, log = FakeAlpacaBanks(), FakePlaid(), []
    alpaca = AlpacaClient(
        "k", "s", "https://broker-api.sandbox.alpaca.markets",
        log=lambda *a: log.append(("alpaca", *a)), transport=httpx.MockTransport(alpaca_fake.handler),
    )  # fmt: skip
    plaid = PlaidClient(
        "id", "secret", log=lambda *a: log.append(("plaid", *a)), transport=httpx.MockTransport(plaid_fake.handler)
    )
    return s, Custodians(sim=c.sim, alpaca=alpaca, live_account_id=ACCOUNT), plaid, alpaca_fake, plaid_fake, log


def _link(s, c, plaid, mode="plaid_processor"):
    return services.link_bank(
        s, c, plaid, s.accounts["A-1"], public_token="public-sandbox-xyz", plaid_account_id="acc-chk",
        funding_mode=mode, now=NOW,
    )  # fmt: skip


def test_linking_replaces_the_alpaca_bank_with_the_plaid_account(banks):
    s, c, plaid, alpaca_fake, _, _ = banks
    bank = _link(s, c, plaid)
    assert (bank.source, bank.funding, bank.institution, bank.mask) == (
        "plaid",
        "plaid_processor",
        "First Platypus Bank",
        "0000",
    )
    statuses = {r["id"]: r["status"] for r in alpaca_fake.relationships}
    assert statuses["rel-test"] == "CANCELED" and statuses[bank.broker_relationship_id] == "APPROVED"
    assert s.accounts["A-1"].bank.funding == "plaid_processor"


def test_alpaca_rejecting_the_processor_token_falls_back_to_the_test_bank(banks):
    s, c, plaid, alpaca_fake, _, _ = banks
    alpaca_fake.accept_processor_token = False
    bank = _link(s, c, plaid)
    assert bank.source == "plaid" and bank.funding == "alpaca_test_bank"
    active = [r for r in alpaca_fake.relationships if r["status"] == "APPROVED"]
    assert len(active) == 1 and active[0]["nickname"] == "Demo Checking"


def test_plaid_failure_leaves_alpaca_untouched(banks):
    s, c, plaid, alpaca_fake, plaid_fake, _ = banks
    plaid_fake.processor_ok = False
    with pytest.raises(ApiError):
        _link(s, c, plaid)
    assert [r["status"] for r in alpaca_fake.relationships] == ["APPROVED"]
    assert not any(call.startswith("DELETE") for call in alpaca_fake.calls)


def test_balance_check_blocks_deposits_the_bank_cannot_cover(banks):
    s, c, plaid, alpaca_fake, plaid_fake, _ = banks
    _link(s, c, plaid)
    plaid_fake.available = "100.25"
    with pytest.raises(ApiError) as e:
        services.deposit(s, c, s.accounts["A-1"], D("150.00"), NOW, plaid)
    assert e.value.code == "insufficient_bank_funds" and not alpaca_fake.transfers
    t = services.deposit(s, c, s.accounts["A-1"], D("100.25"), NOW, plaid)
    assert t.source == "alpaca" and t.external_id in alpaca_fake.transfers


def test_tokens_never_reach_the_api_or_the_log(banks):
    s, c, plaid, _, _, log = banks
    bank = _link(s, c, plaid)
    out = BankLinkOut.model_validate(bank).model_dump_json()
    assert "access-sandbox" not in out and "item-1" not in out
    dumped = json.dumps([entry[4] for entry in log])
    for secret in ("access-sandbox-secret", "processor-sandbox-secret", "public-sandbox-xyz"):
        assert secret not in dumped
    assert any(entry[0] == "plaid" and entry[2] == "/processor/token/create" for entry in log)


def test_link_routes_need_plaid_configured(client):
    from tests.conftest import login

    login(client, "customer")
    r = client.post("/api/plaid/link-token")
    assert r.status_code == 503 and r.json()["error"]["code"] == "plaid_not_configured"


def test_async_rejection_falls_back_to_the_test_bank_on_the_next_poll(banks):
    from datetime import timedelta

    s, c, plaid, alpaca_fake, _, _ = banks
    real_handler = alpaca_fake.handler

    def queued_first(req: httpx.Request) -> httpx.Response:  # Alpaca accepts, then decides later
        resp = real_handler(req)
        is_plaid_link = req.method == "POST" and b"processor_token" in req.content
        if is_plaid_link and resp.status_code == 200:
            alpaca_fake.relationships[-1]["status"] = "QUEUED"
            return httpx.Response(200, json=alpaca_fake.relationships[-1])
        return resp

    c.alpaca._http._transport = httpx.MockTransport(queued_first)
    bank = _link(s, c, plaid)
    assert bank.funding == "plaid_processor_pending"
    with pytest.raises(ApiError) as e:
        services.deposit(s, c, s.accounts["A-1"], D("10.00"), NOW, plaid)
    assert e.value.code == "bank_not_ready"

    alpaca_fake.relationships[-1]["status"] = "REJECTED"  # e.g. bank owner name doesn't match
    services.sync(s, c, NOW + timedelta(minutes=1))
    assert bank.funding == "alpaca_test_bank"
    assert (
        alpaca_fake.relationships[-1]["status"] == "APPROVED"
        and alpaca_fake.relationships[-1]["nickname"] == "Demo Checking"
    )
    assert services.deposit(s, c, s.accounts["A-1"], D("10.00"), NOW, plaid).source == "alpaca"


def test_linking_is_refused_when_the_alpaca_account_is_closed(banks):
    s, c, plaid, alpaca_fake, _, _ = banks
    alpaca_fake.account_status = "ACCOUNT_CLOSED"  # e.g. "Reset sandbox" in Alpaca's dashboard
    with pytest.raises(ApiError) as e:
        _link(s, c, plaid)
    assert e.value.code == "custodian_account_inactive"
    assert [r["status"] for r in alpaca_fake.relationships] == ["APPROVED"]  # nothing touched


def test_fallback_test_bank_waits_for_its_own_approval(banks):
    from datetime import timedelta

    s, c, plaid, alpaca_fake, _, _ = banks
    real_handler = alpaca_fake.handler

    def everything_queued(req: httpx.Request) -> httpx.Response:  # every new link starts QUEUED
        resp = real_handler(req)
        if req.method == "POST" and req.url.path.endswith("ach_relationships") and resp.status_code == 200:
            alpaca_fake.relationships[-1]["status"] = "QUEUED"
            return httpx.Response(200, json=alpaca_fake.relationships[-1])
        return resp

    c.alpaca._http._transport = httpx.MockTransport(everything_queued)
    bank = _link(s, c, plaid)
    assert bank.funding == "plaid_processor_pending"

    alpaca_fake.relationships[-1]["status"] = "REJECTED"  # owner name doesn't match
    services.sync(s, c, NOW + timedelta(minutes=1))
    assert bank.funding == "alpaca_test_bank_pending"

    calls_before = len(alpaca_fake.calls)
    with pytest.raises(ApiError) as e:
        services.deposit(s, c, s.accounts["A-1"], D("10.00"), NOW, plaid)
    assert e.value.code == "bank_not_ready"
    assert not any("transfers" in call for call in alpaca_fake.calls[calls_before:])  # refused before asking Alpaca

    alpaca_fake.relationships[-1]["status"] = "APPROVED"
    services.sync(s, c, NOW + timedelta(minutes=2))
    assert bank.funding == "alpaca_test_bank"
    assert services.deposit(s, c, s.accounts["A-1"], D("10.00"), NOW, plaid).source == "alpaca"
