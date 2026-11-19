"""LIVE bank data: Plaid (sandbox).

Used for linking the customer's bank (Link → public token → access token), a balance check
before every deposit, and a processor token that lets Alpaca pull ACH from that account.
Credentials travel in headers (never in a logged body); tokens and account numbers are
masked in integration_log.
"""

import json
from decimal import Decimal
from typing import Any

import httpx

from backend.errors import ApiError
from backend.integrations.alpaca import LogFn, sanitize
from backend.money import D, jsonable

SOURCE = "plaid"
BASE_URL = "https://sandbox.plaid.com"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
SECRET_FIELDS = {"access_token", "public_token", "processor_token", "link_token", "account", "routing", "wire_routing"}


def _mask(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("***" if k in SECRET_FIELDS else _mask(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [_mask(v) for v in value]
    return value


class PlaidClient:
    source = SOURCE

    def __init__(
        self, client_id: str, secret: str, log: LogFn | None = None, transport: httpx.BaseTransport | None = None
    ) -> None:
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"PLAID-CLIENT-ID": client_id, "PLAID-SECRET": secret, "Plaid-Version": "2020-09-14"},
            timeout=TIMEOUT,
            transport=transport,
        )
        self._log = log

    def _call(self, path: str, body: dict) -> dict:
        try:
            r = self._http.post(path, json=body)
        except httpx.HTTPError as e:
            self._write("POST", path, None, {"request": body, "error": type(e).__name__})
            raise ApiError(502, "bank_unavailable", "Can't reach Plaid. Try again.") from e
        data = json.loads(r.content, parse_float=Decimal) if r.content else {}  # balances never touch a float
        self._write("POST", path, r.status_code, {"request": body, "response": data})
        if r.status_code >= 400:
            msg = data.get("display_message") or data.get("error_message") or "error"
            raise ApiError(502, "bank_error", f"Plaid: {msg} ({data.get('error_code', r.status_code)})")
        return data

    def _write(self, method: str, path: str, status: int | None, body: dict) -> None:
        if self._log:
            self._log(method, path, status, jsonable(sanitize(_mask(body))))

    # ---- Link ----------------------------------------------------------------------

    def create_link_token(self, user_id: str) -> dict:
        return self._call(
            "/link/token/create",
            {
                "user": {"client_user_id": user_id},
                "client_name": "Corgi Invest",
                "products": ["auth"],  # account + routing numbers, needed for the Alpaca processor token
                "country_codes": ["US"],
                "language": "en",
                "account_filters": {"depository": {"account_subtypes": ["checking", "savings"]}},
            },
        )

    def exchange_public_token(self, public_token: str) -> dict:
        return self._call("/item/public_token/exchange", {"public_token": public_token})

    def institution_name(self, access_token: str) -> str:
        item = self._call("/item/get", {"access_token": access_token})["item"]
        inst_id = item.get("institution_id")
        if not inst_id:
            return "Linked bank"
        inst = self._call("/institutions/get_by_id", {"institution_id": inst_id, "country_codes": ["US"]})
        return inst["institution"]["name"]

    def account(self, access_token: str, account_id: str | None) -> dict:
        """The chosen account, or the first checking (then savings) account if none was chosen."""
        accounts = [a for a in self._call("/accounts/get", {"access_token": access_token})["accounts"]
                    if a.get("type") == "depository"]  # fmt: skip
        if account_id is None:
            accounts.sort(key=lambda a: a.get("subtype") != "checking")
            match = accounts[0] if accounts else None
        else:
            match = next((a for a in accounts if a["account_id"] == account_id), None)
        if match is None:
            raise ApiError(422, "unsupported_account", "Pick a checking or savings account.")
        return match

    # ---- money ---------------------------------------------------------------------

    def available_balance(self, access_token: str, account_id: str) -> Decimal | None:
        """Real-time available balance (falls back to current). None if the bank doesn't say."""
        data = self._call(
            "/accounts/balance/get", {"access_token": access_token, "options": {"account_ids": [account_id]}}
        )
        balances = data["accounts"][0]["balances"]
        value = balances.get("available")
        if value is None:
            value = balances.get("current")
        return None if value is None else D(value)

    def processor_token(self, access_token: str, account_id: str, processor: str = "alpaca") -> str:
        data = self._call(
            "/processor/token/create", {"access_token": access_token, "account_id": account_id, "processor": processor}
        )
        return data["processor_token"]
