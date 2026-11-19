"""LIVE custodian: Alpaca Broker API (sandbox).

One thin client. Every call has a timeout and is written to `integration_log` (sanitized:
names, tax ids, contact details and bank numbers are masked), which is the sandbox evidence
for the submission. Alpaca's JSON is mapped to our own event types here, at the boundary;
nothing past this module sees an Alpaca payload.

Status updates come from polling (see ingestion.poll_alpaca): our pending transfers and open
orders are looked up by id, and each status change becomes an event with a stable external id
(e.g. "<transfer id>:COMPLETE"), so polling the same state twice changes nothing.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx

from backend.errors import ApiError
from backend.models import NormalizedEvent
from backend.money import D, fmt, round_cash

SOURCE = "alpaca"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)

# Masked in the integration log (keys, at any depth).
SENSITIVE = {
    "given_name", "family_name", "middle_name", "date_of_birth", "tax_id", "email_address", "phone_number",
    "street_address", "unit", "postal_code", "bank_account_number", "bank_routing_number", "account_owner_name",
    "ip_address", "processor_token", "access_token",
}  # fmt: skip

LogFn = Callable[[str, str, int | None, dict[str, Any]], None]  # (method, path, status, body)


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if k in SENSITIVE else sanitize(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    return value


def parse_ts(value: str | None) -> datetime | None:
    """Alpaca timestamps can carry nanoseconds; Python keeps microseconds."""
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    if "." in text:
        head, rest = text.split(".", 1)
        digits = "".join(ch for ch in rest if ch.isdigit())
        tz = rest[len(digits) :]
        text = f"{head}.{digits[:6].ljust(6, '0')}{tz}"
    ts = datetime.fromisoformat(text)
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


class AlpacaClient:
    source = SOURCE

    def __init__(
        self,
        key: str,
        secret: str,
        base_url: str,
        log: LogFn | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if "sandbox" not in base_url:
            raise ValueError("Alpaca client is sandbox-only")
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"), auth=(key, secret), timeout=TIMEOUT, transport=transport
        )
        self._log = log

    def _call(self, method: str, path: str, *, json: Any = None, params: dict | None = None) -> Any:
        status, body = self._send(method, path, json=json, params=params)
        if status >= 400:
            detail = body.get("message") if isinstance(body, dict) else None
            raise ApiError(502, "custodian_error", f"Alpaca rejected the request ({status}): {detail or 'error'}")
        return body

    def _send(self, method: str, path: str, *, json: Any = None, params: dict | None = None) -> tuple[int, Any]:
        """One logged HTTP call; returns (status, body) without raising on 4xx/5xx."""
        try:
            r = self._http.request(method, path, json=json, params=params)
        except httpx.HTTPError as e:
            self._write_log(method, path, None, {"request": json or params, "error": type(e).__name__})
            raise ApiError(502, "custodian_unavailable", "Can't reach the custodian (Alpaca). Try again.") from e
        try:
            body = r.json()
        except ValueError:
            body = {"text": r.text[:500]}
        self._write_log(method, path, r.status_code, {"request": json or params, "response": body})
        return r.status_code, body

    def _write_log(self, method: str, path: str, status: int | None, body: dict[str, Any]) -> None:
        if self._log:
            self._log(method, path, status, sanitize(body))

    # ---- accounts ------------------------------------------------------------------

    def create_account(self, payload: dict) -> dict:
        return self._call("POST", "/v1/accounts", json=payload)

    def get_account(self, account_id: str) -> dict:
        return self._call("GET", f"/v1/accounts/{account_id}")

    def create_ach_relationship(self, account_id: str, payload: dict) -> dict:
        return self._call("POST", f"/v1/accounts/{account_id}/ach_relationships", json=payload)

    def delete_ach_relationship(self, account_id: str, relationship_id: str) -> None:
        self._call("DELETE", f"/v1/accounts/{account_id}/ach_relationships/{relationship_id}")

    def list_ach_relationships(self, account_id: str) -> list[dict]:
        return self._call("GET", f"/v1/accounts/{account_id}/ach_relationships")

    def active_ach_relationship(self, account_id: str) -> dict:
        approved = [r for r in self.list_ach_relationships(account_id) if r.get("status") == "APPROVED"]
        if not approved:
            raise ApiError(
                409, "bank_not_ready", "The linked bank isn't approved at the custodian yet. Try again shortly."
            )
        return max(approved, key=lambda r: r.get("created_at", ""))

    # ---- money movement ------------------------------------------------------------

    def create_transfer(self, account_id: str, amount: Decimal, relationship_id: str) -> dict:
        return self._call(
            "POST",
            f"/v1/accounts/{account_id}/transfers",
            json={
                "transfer_type": "ach",
                "relationship_id": relationship_id,
                "amount": fmt(amount),
                "direction": "INCOMING",
            },
        )

    def journal_cash(self, from_account: str, to_account: str, amount: Decimal) -> dict:
        """Instant cash journal (JNLC) between two accounts. Only used to empty the sandbox account
        on reset: unlike an ACH withdrawal it doesn't wait for deposits to clear."""
        return self._call(
            "POST",
            "/v1/journals",
            json={"entry_type": "JNLC", "from_account": from_account, "to_account": to_account, "amount": fmt(amount)},
        )

    def cancel_transfer(self, account_id: str, transfer_id: str) -> None:
        self._call("DELETE", f"/v1/accounts/{account_id}/transfers/{transfer_id}")

    def list_transfers(self, account_id: str) -> list[dict]:
        return self._call("GET", f"/v1/accounts/{account_id}/transfers", params={"limit": 100})

    # ---- trading -------------------------------------------------------------------

    def submit_order(self, account_id: str, symbol: str, notional: Decimal, client_order_id: str) -> dict:
        """Idempotent: client_order_id is ours and stable across retries. If Alpaca already has an
        order with it (we sent it before but never recorded the reply), adopt that order."""
        path = f"/v1/trading/accounts/{account_id}/orders"
        status, body = self._send(
            "POST",
            path,
            json={
                "symbol": symbol,
                "notional": fmt(notional),
                "side": "buy",
                "type": "market",
                "time_in_force": "day",
                "client_order_id": client_order_id,
            },
        )
        if status == 422 and "client_order_id must be unique" in str(body):
            return self.order_by_client_id(account_id, client_order_id)
        if status >= 400:
            detail = body.get("message") if isinstance(body, dict) else None
            raise ApiError(502, "custodian_error", f"Alpaca rejected the order ({status}): {detail or 'error'}")
        return body

    def order_by_client_id(self, account_id: str, client_order_id: str) -> dict:
        return self._call(
            "GET",
            f"/v1/trading/accounts/{account_id}/orders:by_client_order_id",
            params={"client_order_id": client_order_id},
        )

    def get_order(self, account_id: str, order_id: str) -> dict:
        return self._call("GET", f"/v1/trading/accounts/{account_id}/orders/{order_id}")

    def list_orders(self, account_id: str) -> list[dict]:
        return self._call("GET", f"/v1/trading/accounts/{account_id}/orders", params={"status": "all", "limit": 500})

    def trading_account(self, account_id: str) -> dict:
        return self._call("GET", f"/v1/trading/accounts/{account_id}/account")

    def cancel_open_orders(self, account_id: str) -> None:
        self._call("DELETE", f"/v1/trading/accounts/{account_id}/orders")

    def close_all_positions(self, account_id: str) -> None:
        """Market-sells everything. Fills only during market hours."""
        self._call("DELETE", f"/v1/trading/accounts/{account_id}/positions", params={"cancel_orders": "true"})

    def positions(self, account_id: str) -> list[dict]:
        return self._call("GET", f"/v1/trading/accounts/{account_id}/positions")


# Alpaca's documented sandbox test bank: the funding fallback when Plaid isn't used.
TEST_BANK = {
    "account_owner_name": "Alex Rivera",
    "bank_account_type": "CHECKING",
    "bank_account_number": "32131231abc",
    "bank_routing_number": "123103716",
    "nickname": "Demo Checking",
}

LIVE_RELATIONSHIP = {"QUEUED", "PENDING", "APPROVED", "SUBMITTED"}  # Alpaca allows one of these per account


# ---- mapping to our events --------------------------------------------------------------

TRANSFER_FAILED = {"CANCELED", "REJECTED", "RETURNED"}
ORDER_CLOSED = {"canceled", "expired", "rejected", "done_for_day", "suspended", "stopped"}


def fill_cost(order: dict) -> Decimal:
    """What the fill actually cost: filled qty × average price, rounded to the cent (we post cash)."""
    return round_cash(D(order["filled_qty"]) * D(order["filled_avg_price"]))


def transfer_event(t: dict, our_account_id: str) -> NormalizedEvent | None:
    status = t.get("status", "")
    occurred = parse_ts(t.get("updated_at")) or parse_ts(t.get("created_at")) or datetime.now(UTC)
    base = {"activity_id": t["id"], "transfer_id": t["id"], "amount": fmt(D(t["amount"])), "status": status}
    if status == "COMPLETE":
        return NormalizedEvent(
            our_account_id, SOURCE, f"{t['id']}:COMPLETE", "transfer.settled", occurred,
            f"ACH deposit ${fmt(D(t['amount']))} settled", base,
        )  # fmt: skip
    if status in TRANSFER_FAILED:
        return NormalizedEvent(
            our_account_id, SOURCE, f"{t['id']}:{status}", "transfer.failed", occurred,
            f"ACH deposit ${fmt(D(t['amount']))} {status.lower()}", {**base, "reason": t.get("reason") or ""},
        )  # fmt: skip
    return None


def order_event(o: dict, our_account_id: str) -> NormalizedEvent | None:
    status = o.get("status", "")
    filled_qty = D(o.get("filled_qty") or "0")
    occurred = parse_ts(o.get("filled_at")) or parse_ts(o.get("updated_at")) or datetime.now(UTC)
    payload = {"activity_id": o["id"], "order_id": o["id"], "symbol": o["symbol"], "status": status}
    if filled_qty > 0:
        payload |= {"qty": fmt(filled_qty), "price": fmt(D(o["filled_avg_price"])), "notional": fmt(fill_cost(o))}
    if status == "filled":
        return NormalizedEvent(
            our_account_id, SOURCE, f"{o['id']}:filled", "order.filled", occurred,
            f"Buy {o['symbol']} {payload['qty']} sh @ ${payload['price']} (${payload['notional']})", payload,
        )  # fmt: skip
    if status == "partially_filled":
        return NormalizedEvent(
            our_account_id, SOURCE, f"{o['id']}:partially_filled", "order.partially_filled", occurred,
            f"Buy {o['symbol']} partially filled ({payload['qty']} sh so far)", payload,
        )  # fmt: skip
    if status in ORDER_CLOSED:
        return NormalizedEvent(
            our_account_id, SOURCE, f"{o['id']}:{status}", "order.closed", occurred,
            f"Buy {o['symbol']} {status}" + (f" after filling {payload['qty']} sh" if filled_qty > 0 else ""), payload,
        )  # fmt: skip
    return None
