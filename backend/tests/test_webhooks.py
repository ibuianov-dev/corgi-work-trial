"""Plaid webhooks over HTTP: signature checks, dedupe, order-independence, and the bank connection.

The fake Plaid signs webhooks with its own P-256 key and serves the public half from
/webhook_verification_key/get, like the real one. No network.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from backend import services
from backend.api import banking, customer, webhooks
from backend.config import get_settings
from backend.integrations import plaid as plaid_api
from backend.integrations.plaid import PlaidClient
from backend.models import BankLink, ExternalEvent, IntegrationLog
from backend.runtime import get_custodians
from backend.store import DB
from tests.conftest import NOW, login
from tests.test_plaid import FakePlaid

ITEM = "item-1"  # what FakePlaid's /item/public_token/exchange returns


class SigningPlaid(FakePlaid):
    def __init__(self) -> None:
        super().__init__(available="5000")
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.kid = "kid-1"
        self.item_error: str | None = None  # the bank link's current state at Plaid
        self.bodies: dict[str, dict] = {}

    def handler(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        body = json.loads(req.content) if req.content else {}
        self.bodies[path] = body
        if path == "/webhook_verification_key/get":
            self.calls.append(path)
            if body["key_id"] != self.kid:
                return httpx.Response(400, json={"error_type": "INVALID_INPUT", "error_code": "INVALID_KEY_ID"})
            jwk = jwt.algorithms.ECAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            return httpx.Response(
                200, json={"key": {**jwk, "kid": self.kid, "alg": "ES256", "created_at": 1, "expired_at": None}}
            )
        error = {"error_type": "ITEM_ERROR", "error_code": self.item_error, "error_message": "x"}
        if path == "/item/get" and body.get("access_token") and self.item_error:
            self.calls.append(path)
            if self.item_error in plaid_api.REVOKED_CODES - {"USER_PERMISSION_REVOKED"}:
                return httpx.Response(400, json=error)  # the call itself fails
            return httpx.Response(200, json={"item": {"institution_id": "ins_109508", "error": error}})
        if path == "/accounts/balance/get" and self.item_error:
            self.calls.append(path)
            return httpx.Response(400, json=error)
        return super().handler(req)

    def sign(self, body: bytes, *, iat: datetime | None = None, key=None, kid: str | None = None) -> str:
        claims = {
            "iat": int((iat or datetime.now(UTC)).timestamp()),
            "request_body_sha256": hashlib.sha256(body).hexdigest(),
        }
        return jwt.encode(claims, key or self.key, algorithm="ES256", headers={"kid": kid or self.kid})


@pytest.fixture
def hooked(client, monkeypatch):
    """A customer whose bank is linked through (fake) Plaid, and routes that use that fake."""
    plaid_api.reset_webhook_key_cache()
    fake = SigningPlaid()
    plaid = PlaidClient("id", "secret", transport=httpx.MockTransport(fake.handler))
    for module in (webhooks, banking, customer):
        monkeypatch.setattr(module, "plaid_client", lambda: plaid)
    with DB.tx() as s:
        services.link_bank(
            s, get_custodians(s), plaid, s.accounts["A-1"], public_token="public-sandbox-xyz",
            plaid_account_id="acc-chk", funding_mode="plaid_processor", now=NOW,
        )  # fmt: skip
    return client, fake


def send(client, fake: SigningPlaid, payload: dict | bytes, **sign_kw) -> httpx.Response:
    body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return client.post("/api/webhooks/plaid", content=body, headers={"Plaid-Verification": fake.sign(body, **sign_kw)})


def item_webhook(code: str, **extra) -> dict:
    return {"webhook_type": "ITEM", "webhook_code": code, "item_id": ITEM, "environment": "sandbox", **extra}


LOGIN_ERROR = item_webhook("ERROR", error={"error_type": "ITEM_ERROR", "error_code": "ITEM_LOGIN_REQUIRED"})


def bank() -> BankLink:
    with DB.tx() as s:
        b = s.accounts["A-1"].bank
        assert b is not None
        return b


def plaid_events() -> list[ExternalEvent]:
    with DB.tx() as s:
        return [e for e in s.events.values() if e.source == "plaid"]


def deposit(client, amount: str = "100.00") -> httpx.Response:
    return client.post("/api/deposits", json={"amount": amount}, headers={"Idempotency-Key": str(uuid.uuid4())})


def test_login_error_marks_the_bank_and_blocks_deposits(hooked):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    r = send(client, fake, LOGIN_ERROR)
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert (bank().connection, bank().connection_error) == ("needs_reconnect", "ITEM_LOGIN_REQUIRED")
    [ev] = plaid_events()
    assert (ev.type, ev.status, ev.payload["error_code"]) == ("bank.item_error", "processed", "ITEM_LOGIN_REQUIRED")

    login(client, "customer")
    calls_before = len(fake.calls)
    r = deposit(client)
    assert r.status_code == 409 and r.json()["error"]["code"] == "bank_needs_reconnect"
    assert "/accounts/balance/get" not in fake.calls[calls_before:]  # refused before asking the bank
    assert client.get("/api/portfolio").json()["bank"]["connection"] == "needs_reconnect"


@pytest.mark.parametrize(
    "tamper",
    ["missing", "wrong_key", "unknown_kid", "stale", "body_changed"],
)
def test_unverified_webhooks_are_rejected_and_never_processed(hooked, tamper):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    body = json.dumps(LOGIN_ERROR).encode()
    headers = {
        "missing": {},
        "wrong_key": {"Plaid-Verification": fake.sign(body, key=ec.generate_private_key(ec.SECP256R1()))},
        "unknown_kid": {"Plaid-Verification": fake.sign(body, kid="kid-forged")},
        "stale": {"Plaid-Verification": fake.sign(body, iat=datetime.now(UTC) - timedelta(minutes=6))},
        "body_changed": {"Plaid-Verification": fake.sign(body)},
    }[tamper]
    sent = body.replace(b"ITEM_LOGIN_REQUIRED", b"ITEM_LOCKED") if tamper == "body_changed" else body
    r = client.post("/api/webhooks/plaid", content=sent, headers=headers)
    assert r.status_code == 401 and r.json()["error"]["code"] == "invalid_signature"
    assert plaid_events() == [] and bank().connection == "ok"
    with DB.tx() as s:
        last = s.session.query(IntegrationLog).order_by(IntegrationLog.id.desc()).first()
        assert (last.direction, last.status, last.body["verified"]) == ("in", 401, False)


def key_lookups(fake: SigningPlaid) -> int:
    return fake.calls.count("/webhook_verification_key/get")


def test_junk_is_rejected_without_calling_plaid(hooked):
    client, fake = hooked
    body = json.dumps(LOGIN_ERROR).encode()
    for headers in (
        {"Plaid-Verification": fake.sign(body, kid="kid-x", iat=datetime.now(UTC) - timedelta(hours=1))},  # old
        {"Plaid-Verification": fake.sign(b"some other body", kid="kid-y")},  # hash doesn't match
        {"Plaid-Verification": fake.sign(body, kid="k" * 500)},  # absurd kid
        {"Plaid-Verification": "not-a-jwt"},
    ):
        assert client.post("/api/webhooks/plaid", content=body, headers=headers).status_code == 401
    assert key_lookups(fake) == 0


def test_a_rejected_kid_is_remembered(hooked):
    client, fake = hooked
    for _ in range(3):
        assert send(client, fake, LOGIN_ERROR, kid="kid-forged").status_code == 401
    assert key_lookups(fake) == 1


def test_made_up_kids_cant_spend_our_plaid_rate_limit(hooked):
    client, fake = hooked
    assert send(client, fake, LOGIN_ERROR, kid="kid-forged-1").status_code == 401
    r = send(client, fake, LOGIN_ERROR, kid="kid-forged-2")
    assert r.status_code == 429 and r.headers["Retry-After"] == "30"
    assert key_lookups(fake) == 1
    with DB.tx() as s:
        last = s.session.query(IntegrationLog).order_by(IntegrationLog.id.desc()).first()
        assert (last.direction, last.status) == ("in", 429)


def test_a_real_webhook_caught_by_the_throttle_gets_through_on_plaids_retry(hooked):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    send(client, fake, LOGIN_ERROR, kid="kid-forged")  # uses up the lookup window
    assert send(client, fake, LOGIN_ERROR).status_code == 429  # real key, not cached yet
    assert plaid_events() == []
    plaid_api._last_key_lookup[0] -= plaid_api.KEY_LOOKUP_INTERVAL  # Plaid retries later
    assert send(client, fake, LOGIN_ERROR).status_code == 200
    assert send(client, fake, LOGIN_ERROR).status_code == 200  # cached now: no lookup, no throttle
    assert key_lookups(fake) == 2 and bank().connection == "needs_reconnect"


def test_a_retried_delivery_is_one_event(hooked):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    assert send(client, fake, LOGIN_ERROR).status_code == 200
    assert send(client, fake, LOGIN_ERROR).status_code == 200
    [ev] = plaid_events()
    assert ev.deliveries == 2 and ev.external_id.startswith(f"{ITEM}:")


def test_out_of_order_webhooks_end_in_plaids_current_state(hooked):
    client, fake = hooked
    # The repair notice arrives first, while the login is actually still broken.
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    send(client, fake, item_webhook("LOGIN_REPAIRED"))
    assert bank().connection == "needs_reconnect"
    # Now it's fixed at Plaid, and the old error notice arrives late: the re-read wins.
    fake.item_error = None
    send(client, fake, LOGIN_ERROR)
    assert (bank().connection, bank().connection_error) == ("ok", None)


def test_an_identical_later_webhook_still_updates_the_bank(hooked):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    send(client, fake, LOGIN_ERROR)
    fake.item_error = None
    send(client, fake, item_webhook("LOGIN_REPAIRED"))
    assert bank().connection == "ok"
    fake.item_error = "ITEM_LOGIN_REQUIRED"  # breaks again: Plaid sends the same body as before
    send(client, fake, LOGIN_ERROR)
    assert bank().connection == "needs_reconnect"
    assert [e.deliveries for e in plaid_events() if e.type == "bank.item_error"] == [2]


def test_revocation_sticks_until_a_bank_is_linked_again(hooked):
    client, fake = hooked
    revoked = item_webhook("USER_PERMISSION_REVOKED", error={"error_code": "USER_PERMISSION_REVOKED"})
    send(client, fake, revoked)
    assert bank().connection == "revoked"
    send(client, fake, item_webhook("LOGIN_REPAIRED"))
    assert bank().connection == "revoked"
    login(client, "customer")
    assert client.post("/api/plaid/reconnected").status_code == 409
    r = client.post("/api/plaid/exchange", json={"public_token": "public-sandbox-2", "account_id": "acc-chk"})
    assert r.status_code == 200 and r.json()["connection"] == "ok"


def test_revoking_only_another_account_changes_nothing(hooked):
    client, fake = hooked
    send(client, fake, item_webhook("USER_ACCOUNT_REVOKED", account_id="acc-savings"))
    assert bank().connection == "ok"
    send(client, fake, item_webhook("USER_ACCOUNT_REVOKED", account_id="acc-chk"))
    assert bank().connection == "revoked"


def test_unknown_bank_links_are_acknowledged_and_ignored(hooked):
    client, fake = hooked
    r = send(client, fake, {**LOGIN_ERROR, "item_id": "item-from-before-a-reset"})
    assert r.status_code == 200 and r.json()["status"] == "ignored"
    assert plaid_events() == []


def test_balance_check_is_the_backstop_for_a_missed_webhook(hooked):
    client, fake = hooked
    fake.item_error = "ITEM_LOGIN_REQUIRED"  # broken at Plaid, but no webhook reached us
    login(client, "customer")
    r = deposit(client)
    assert r.status_code == 409 and r.json()["error"]["code"] == "bank_needs_reconnect"
    assert bank().connection == "needs_reconnect"  # recorded even though the deposit rolled back
    with DB.tx() as s:
        assert not [t for t in s.transfers.values() if t.initiated_at > NOW]


def test_reconnect_with_update_mode(hooked, monkeypatch):
    client, fake = hooked
    monkeypatch.setattr(get_settings(), "plaid_webhook_url", "https://corgi.example/api/webhooks/plaid")
    fake.item_error = "ITEM_LOGIN_REQUIRED"
    send(client, fake, LOGIN_ERROR)
    login(client, "customer")

    assert client.post("/api/plaid/link-token", json={"update": True}).status_code == 200
    sent = fake.bodies["/link/token/create"]
    assert sent["access_token"] == "access-sandbox-secret" and "products" not in sent
    assert sent["webhook"] == "https://corgi.example/api/webhooks/plaid"

    fake.item_error = None  # the customer signed in again inside Link
    r = client.post("/api/plaid/reconnected")
    assert r.status_code == 200 and r.json()["connection"] == "ok"
    assert deposit(client).status_code == 201


def test_new_links_carry_the_webhook_url(hooked, monkeypatch):
    client, fake = hooked
    login(client, "customer")
    client.post("/api/plaid/link-token")
    assert "webhook" not in fake.bodies["/link/token/create"]  # unset: webhooks off
    monkeypatch.setattr(get_settings(), "plaid_webhook_url", "https://corgi.example/api/webhooks/plaid")
    client.post("/api/plaid/link-token")
    sent = fake.bodies["/link/token/create"]
    assert sent["webhook"] == "https://corgi.example/api/webhooks/plaid" and sent["products"] == ["auth"]


def test_pending_disconnect_warns_without_blocking(hooked):
    client, fake = hooked
    send(client, fake, item_webhook("PENDING_DISCONNECT", disconnect_time="2026-11-26T00:00:00Z"))
    b = bank()
    assert b.connection == "ok" and b.disconnect_at == datetime(2026, 11, 26, tzinfo=UTC)
    login(client, "customer")
    assert deposit(client).status_code == 201


def test_changed_bank_numbers_wait_for_ops(hooked):
    client, fake = hooked
    send(client, fake, {"webhook_type": "AUTH", "webhook_code": "DEFAULT_UPDATE", "item_id": ITEM})
    [ev] = plaid_events()
    assert (ev.type, ev.status) == ("bank.numbers_changed", "pending_review")
    assert bank().connection == "ok"


def test_webhooks_need_no_cookie_but_other_routes_still_do(hooked):
    client, fake = hooked
    client.cookies.clear()
    assert send(client, fake, item_webhook("NEW_ACCOUNTS_AVAILABLE")).status_code == 200
    assert client.get("/api/portfolio").status_code == 401
