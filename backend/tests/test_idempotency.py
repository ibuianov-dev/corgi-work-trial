"""Money-moving requests carry an Idempotency-Key: a retry can never move money twice."""

import json
import threading
import uuid
from decimal import Decimal as D

import httpx
from fastapi.testclient import TestClient

from backend.domain import orders
from backend.integrations.alpaca import AlpacaClient
from backend.runtime import get_custodians
from backend.store import DB
from tests.conftest import fund, login
from tests.test_alpaca import ACCOUNT, FakeAlpaca


def _transfers() -> int:
    with DB.tx() as s:
        return len(s.transfers.values())


def test_deposit_retry_with_the_same_key_replays_instead_of_depositing_twice(client):
    login(client, "customer")
    before, headers = _transfers(), {"Idempotency-Key": str(uuid.uuid4())}
    first = client.post("/api/deposits", json={"amount": "250.00"}, headers=headers)
    retry = client.post("/api/deposits", json={"amount": "250.00"}, headers=headers)
    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json() and retry.headers.get("Idempotent-Replayed") == "true"
    assert _transfers() == before + 1


def test_reusing_a_key_for_a_different_request_is_rejected(client):
    login(client, "customer")
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    assert client.post("/api/deposits", json={"amount": "250.00"}, headers=headers).status_code == 201
    r = client.post("/api/deposits", json={"amount": "999.00"}, headers=headers)
    assert r.status_code == 422 and r.json()["error"]["code"] == "idempotency_key_reused"


def test_money_moving_requests_require_a_key(client):
    login(client, "customer")
    for path in ("/api/deposits", "/api/invest"):
        r = client.post(path, json={"amount": "250.00"})
        assert r.status_code == 400 and r.json()["error"]["code"] == "idempotency_key_required"


def test_keys_are_per_user(client):
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    login(client, "customer")
    assert client.post("/api/deposits", json={"amount": "250.00"}, headers=headers).status_code == 201
    login(client, "ops")  # same key, other user: not a replay of the customer's request
    pending = next(e for e in client.get("/api/ops/events").json() if e["status"] == "pending_review")
    r = client.post(f"/api/ops/events/{pending['id']}/apply", json={"reason": "Late BND dividend"}, headers=headers)
    assert r.status_code == 200 and "Idempotent-Replayed" not in r.headers


def test_concurrent_duplicates_create_one_deposit(client):
    login(client, "customer")
    cookies, before = dict(client.cookies), _transfers()
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    barrier, responses = threading.Barrier(4), []
    from backend.main import app

    def send() -> None:
        with TestClient(app, cookies=cookies) as c:
            barrier.wait()
            responses.append(c.post("/api/deposits", json={"amount": "100.00"}, headers=headers))

    threads = [threading.Thread(target=send) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert [r.status_code for r in responses] == [201] * 4
    assert len({r.json()["id"] for r in responses}) == 1  # everyone got the same deposit
    assert _transfers() == before + 1


def test_retried_invest_replays_the_same_orders(client):
    login(client, "customer")
    with DB.tx() as s:
        fund(s, get_custodians(s))
    headers = {"Idempotency-Key": str(uuid.uuid4())}
    first = client.post("/api/invest", json={"amount": "100.00"}, headers=headers).json()
    retry = client.post("/api/invest", json={"amount": "100.00"}, headers=headers).json()
    assert [o["id"] for o in first] == [o["id"] for o in retry]
    with DB.tx() as s:
        assert orders.reserved_cash(s, "A-1") == D("100.00")  # reserved once, not twice


def test_order_ids_sent_to_the_custodian_come_from_the_key():
    a = orders.client_order_id("A-1", "key-123", "O-9", "VTI")
    assert a == orders.client_order_id("A-1", "key-123", "O-42", "VTI")  # retry → same id even with a new row
    assert a != orders.client_order_id("A-1", "key-456", "O-9", "VTI")


def test_alpaca_adopts_an_order_it_already_has():
    """We sent an order and Alpaca took it, but our transaction rolled back before recording it.
    The retry resends the same client_order_id, Alpaca says it's taken, and we adopt the original."""
    fake, by_client_id = FakeAlpaca(), {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "POST" and req.url.path.endswith("/orders"):
            coid = json.loads(req.content)["client_order_id"]
            if coid in by_client_id:
                return httpx.Response(422, json={"code": 42210000, "message": "client_order_id must be unique"})
            resp = fake.handler(req)
            by_client_id[coid] = json.loads(resp.content)
            return resp
        if req.url.path.endswith("orders:by_client_order_id"):
            return httpx.Response(200, json=by_client_id[req.url.params["client_order_id"]])
        return fake.handler(req)

    alpaca = AlpacaClient("k", "s", "https://broker-api.sandbox.alpaca.markets", transport=httpx.MockTransport(handler))
    first = alpaca.submit_order(ACCOUNT, "VTI", D("60.00"), "co_same")
    retry = alpaca.submit_order(ACCOUNT, "VTI", D("60.00"), "co_same")
    assert retry["id"] == first["id"] and len(fake.orders) == 1
