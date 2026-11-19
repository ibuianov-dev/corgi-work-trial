from tests.conftest import login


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
    assert client.post(f"/api/ops/events/{pending[0]['id']}/apply", json={"reason": ""}).status_code == 422
    r = client.post(f"/api/ops/events/{pending[0]['id']}/apply", json={"reason": "Late BND dividend"})
    assert r.status_code == 200 and r.json()["created_by"] == "ops@corgi.demo"

    login(client, "customer")
    [october] = client.get("/api/statements").json()
    assert [v["return"] for v in october["versions"]] == ["0.02061947", "0.02147030"]
    assert october["versions"][1]["correction"]["reason"] == "Late BND dividend"
