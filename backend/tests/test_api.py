import uuid

from tests.conftest import login


def key() -> dict[str, str]:
    return {"Idempotency-Key": str(uuid.uuid4())}


def test_requires_login(client):
    r = client.get("/api/portfolio")
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthenticated"


def test_wrong_password(client):
    r = client.post("/api/auth/login", json={"email": "customer@corgi.demo", "password": "nope"})
    assert r.status_code == 401


def test_customer_cannot_use_ops_routes(client):
    login(client, "customer")
    assert client.get("/api/ops/events").status_code == 403
    assert client.post("/api/ops/events/E-6/apply", json={"reason": "x"}).status_code == 403


def test_ops_cannot_use_customer_routes(client):
    login(client, "ops")
    assert client.get("/api/portfolio").status_code == 403


def test_customer_cannot_reset_or_play_the_custodian(client):
    """Reset wipes the database and empties the live Alpaca account: ops only."""
    login(client, "customer")
    assert client.post("/api/dev/reset").status_code == 403
    report = {"symbol": "VTI", "ex_date": "2026-10-28", "pay_date": "2026-11-02", "rate_per_share": "0.85"}
    assert client.post("/api/ops/custodian/dividends", json=report).status_code == 403
    assert client.get("/api/statements").status_code == 200  # nothing was wiped


def test_reset_records_when_the_live_account_was_swept(client):
    """Reconciliation ignores Alpaca activity from before this (the sandbox keeps it forever)."""
    from backend.store import DB

    login(client, "ops")
    assert client.post("/api/dev/reset").status_code == 204
    with DB.tx() as s:
        assert all(a.live_since is not None for a in s.accounts.values())


def test_cookie_is_httponly(client):
    r = client.post("/api/auth/login", json={"email": "customer@corgi.demo", "password": "demo1234"})
    assert "httponly" in r.headers["set-cookie"].lower()


def test_money_is_serialized_as_strings(client):
    login(client, "customer")
    p = client.get("/api/portfolio").json()
    assert p["contributions"] == "12000.00"
    assert isinstance(p["account_value"], str) and isinstance(p["holdings"][0]["quantity"], str)


def test_full_scenario_over_http(client):
    login(client, "ops")
    client.post("/api/dev/reset")
    pending = [e for e in client.get("/api/ops/events").json() if e["status"] == "pending_review"]
    assert len(pending) == 1
    url = f"/api/ops/events/{pending[0]['id']}/apply"
    assert client.post(url, json={"reason": ""}, headers=key()).status_code == 422
    r = client.post(url, json={"reason": "Late BND dividend"}, headers=key())
    assert r.status_code == 200 and r.json()["created_by"] == "ops@corgi.demo"

    login(client, "customer")
    [october] = client.get("/api/statements").json()
    assert [v["return"] for v in october["versions"]] == ["0.02568209", "0.02681616"]
    assert october["versions"][1]["correction"]["reason"] == "Late BND dividend"


def test_ops_can_introduce_a_late_dividend_once(client):
    login(client, "ops")
    report = {"symbol": "BND", "ex_date": "2026-10-30", "pay_date": "2026-11-05", "rate_per_share": "0.205"}
    r = client.post("/api/ops/custodian/dividends", json=report)
    assert r.status_code == 409 and r.json()["error"]["code"] == "already_reported"  # seeded report exists

    bad = [
        ({**report, "symbol": "AAPL"}, "unknown_symbol"),
        ({**report, "ex_date": "2026-09-01", "pay_date": "2026-09-05"}, "not_entitled"),  # before any shares
        ({**report, "rate_per_share": "-1"}, "invalid_rate"),
        ({**report, "ex_date": "2099-01-01", "pay_date": "2099-01-02"}, "future_ex_date"),
    ]
    for body, code in bad:
        r = client.post("/api/ops/custodian/dividends", json=body)
        assert r.status_code == 422 and r.json()["error"]["code"] == code, body

    r = client.post("/api/ops/custodian/dividends", json={**report, "symbol": "VTI", "rate_per_share": "0.85"})
    assert r.status_code == 201 and r.json()["status"] == "pending_review"  # October is frozen → needs review
    assert r.json()["payload"]["amount"] == "21.21"  # 24.954212454 sh × $0.85


def test_ops_sees_statements_without_marking_them_viewed(client):
    login(client, "ops")
    pending = next(e for e in client.get("/api/ops/events").json() if e["status"] == "pending_review")
    client.post(f"/api/ops/events/{pending['id']}/apply", json={"reason": "Late BND dividend"}, headers=key())
    [october] = client.get("/api/ops/statements").json()
    v1, v2 = october["versions"]
    assert (v1["return"], v2["return"]) == ("0.02568209", "0.02681616")
    assert (
        v2["inputs"]["accrued_dividends"] == "10.17" and v2["first_viewed_at"] is None
    )  # ops looking ≠ customer seeing

    login(client, "customer")
    client.get("/api/statements")  # reading is read-only
    assert client.get("/api/statements").json()[0]["versions"][1]["first_viewed_at"] is None
    assert client.post("/api/statements/seen").status_code == 204  # the page reports it was shown
    [_, v2] = client.get("/api/statements").json()[0]["versions"]
    assert client.post("/api/statements/seen").status_code == 204
    assert client.get("/api/statements").json()[0]["versions"][1]["first_viewed_at"] == v2["first_viewed_at"]
    login(client, "ops")
    assert client.get("/api/ops/statements").json()[0]["versions"][1]["first_viewed_at"] is not None
