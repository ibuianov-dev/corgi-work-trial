"""LIVE bank data: Plaid (sandbox).

Used for linking the customer's bank (Link → public token → access token), a balance check
before every deposit, a processor token that lets Alpaca pull ACH from that account, and
webhooks that tell us when the bank connection breaks. Credentials travel in headers (never
in a logged body); tokens and account numbers are masked in integration_log.

Webhooks (see backend/AGENTS.md → Webhooks): `verify_webhook` checks the Plaid-Verification
JWT against the raw body; `webhook_event` maps the payload to our own event type.
"""

import hashlib
import hmac
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import jwt

from backend.errors import ApiError
from backend.integrations.alpaca import LogFn, parse_ts, sanitize
from backend.models import NormalizedEvent
from backend.money import D, jsonable

SOURCE = "plaid"
BASE_URL = "https://sandbox.plaid.com"
TIMEOUT = httpx.Timeout(15.0, connect=5.0)
SECRET_FIELDS = {"access_token", "public_token", "processor_token", "link_token", "account", "routing", "wire_routing"}

# Bank connection states (bank_links.connection).
OK, NEEDS_RECONNECT, REVOKED = "ok", "needs_reconnect", "revoked"
# Item errors that mean access is gone for good: only linking a bank again helps.
REVOKED_CODES = {"USER_PERMISSION_REVOKED", "USER_ACCOUNT_REVOKED", "ITEM_NOT_FOUND", "ACCESS_NOT_GRANTED"}
WEBHOOK_MAX_AGE = timedelta(minutes=5)  # Plaid: reject webhooks whose JWT is older than this


class PlaidApiError(ApiError):
    """A Plaid error response, keeping Plaid's own error type and code."""

    def __init__(self, message: str, error_type: str, error_code: str) -> None:
        super().__init__(502, "bank_error", message)
        self.error_type, self.error_code = error_type, error_code

    @property
    def is_item_error(self) -> bool:
        """About this bank link (login, permissions), not a passing outage."""
        return self.error_type == "ITEM_ERROR" or self.error_code in REVOKED_CODES


class WebhookRejected(Exception):
    """The webhook failed verification. Never processed; answered with 401."""


class WebhookThrottled(Exception):
    """An unknown signing key id arrived too soon after the last lookup. Answered with 429 and
    Retry-After, which Plaid honors, so a real webhook signed with a newly rotated key is delayed,
    not lost, while a flood of made-up key ids can't spend our Plaid rate limit."""


# Guarding the key lookup (one Plaid API call per unknown kid).
KID_MAX_LEN = 128
KEY_LOOKUP_INTERVAL = timedelta(seconds=10)  # at most one lookup of an unknown kid per interval
REJECTED_KID_TTL = timedelta(minutes=10)
REJECTED_KID_MAX = 1000


def parse_when(value: Any) -> datetime | None:
    """Plaid timestamps are unix seconds or ISO 8601 strings."""
    if value is None or value == "":
        return None
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value, UTC)
    return parse_ts(str(value))


def _unverified_claims(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as e:
        raise WebhookRejected("malformed JWT") from e


def _check_claims(claims: dict[str, Any], body: bytes, now: datetime) -> None:
    try:
        issued = datetime.fromtimestamp(int(claims["iat"]), UTC)
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        raise WebhookRejected("JWT has no valid iat") from None
    if now - issued > WEBHOOK_MAX_AGE:
        raise WebhookRejected("JWT is older than 5 minutes")
    expected = str(claims.get("request_body_sha256", ""))
    if not hmac.compare_digest(hashlib.sha256(body).hexdigest(), expected):
        raise WebhookRejected("body doesn't match request_body_sha256")


def connection_for(error_code: str | None) -> str:
    if error_code is None:
        return OK
    return REVOKED if error_code in REVOKED_CODES else NEEDS_RECONNECT


# Per process (a function instance on Vercel): signing keys by kid, kids Plaid didn't know
# (→ when we stop remembering them), and when we last looked up an unknown kid.
_webhook_keys: dict[str, dict] = {}
_rejected_kids: dict[str, datetime] = {}
_last_key_lookup: list[datetime] = []


def reset_webhook_key_cache() -> None:
    _webhook_keys.clear()
    _rejected_kids.clear()
    _last_key_lookup.clear()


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
            code = data.get("error_code") or str(r.status_code)
            raise PlaidApiError(f"Plaid: {msg} ({code})", data.get("error_type") or "", code)
        return data

    def _write(self, method: str, path: str, status: int | None, body: dict) -> None:
        if self._log:
            self._log(method, path, status, jsonable(sanitize(_mask(body))))

    # ---- Link ----------------------------------------------------------------------

    def create_link_token(self, user_id: str, webhook: str | None = None, access_token: str | None = None) -> dict:
        """A new link, or with `access_token` Link's update mode (repair an existing bank link)."""
        body: dict[str, Any] = {
            "user": {"client_user_id": user_id},
            "client_name": "Corgi Invest",
            "country_codes": ["US"],
            "language": "en",
        }
        if access_token:
            body["access_token"] = access_token
        else:
            body["products"] = ["auth"]  # account + routing numbers, needed for the Alpaca processor token
            body["account_filters"] = {"depository": {"account_subtypes": ["checking", "savings"]}}
        if webhook:
            body["webhook"] = webhook
        return self._call("/link/token/create", body)

    def item_error(self, access_token: str) -> str | None:
        """Plaid's current error code for this bank link (None = healthy). Passing outages raise."""
        try:
            error = self._call("/item/get", {"access_token": access_token})["item"].get("error")
        except PlaidApiError as e:
            if e.is_item_error:
                return e.error_code
            raise
        return (error or {}).get("error_code") or None

    # ---- webhooks ------------------------------------------------------------------

    def verify_webhook(self, body: bytes, token: str | None, now: datetime) -> None:
        """Raise WebhookRejected unless `token` (the Plaid-Verification header) is a fresh ES256
        JWT signed by Plaid whose request_body_sha256 matches the raw body exactly."""
        if not token:
            raise WebhookRejected("missing Plaid-Verification header")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise WebhookRejected("malformed JWT") from e
        kid = header.get("kid")
        if header.get("alg") != "ES256" or not isinstance(kid, str) or not kid or len(kid) > KID_MAX_LEN:
            raise WebhookRejected("JWT must be ES256 with a kid")
        if kid not in _webhook_keys:
            # Before spending a Plaid call on a new kid, check the (still unsigned) claims: a real
            # webhook is fresh and hashes to this body. Junk and old replays stop here for free.
            _check_claims(_unverified_claims(token), body, now)
        key = self._webhook_key(kid, now)
        try:
            claims = jwt.decode(token, key, algorithms=["ES256"], options={"require": ["iat"], "verify_iat": False})
        except jwt.PyJWTError as e:
            raise WebhookRejected(f"bad signature ({type(e).__name__})") from e
        _check_claims(claims, body, now)  # now signed, so these checks count

    def _webhook_key(self, kid: str, now: datetime) -> jwt.PyJWK:
        jwk = _webhook_keys.get(kid)
        if jwk is None:
            jwk = self._look_up_key(kid, now)
            _webhook_keys[kid] = jwk
        expired = parse_when(jwk.get("expired_at"))
        if expired and expired <= now:
            raise WebhookRejected("signing key has expired")
        public = {k: jwk[k] for k in ("kty", "crv", "x", "y") if k in jwk}
        return jwt.PyJWK(public, algorithm="ES256")

    def _look_up_key(self, kid: str, now: datetime) -> dict:
        """One Plaid call, guarded: kids Plaid already said it doesn't know are refused from memory,
        and unknown kids are looked up at most once per KEY_LOOKUP_INTERVAL."""
        for k, until in list(_rejected_kids.items()):
            if until <= now:
                del _rejected_kids[k]
        if kid in _rejected_kids:
            raise WebhookRejected("unknown key id (remembered)")
        if _last_key_lookup and now - _last_key_lookup[0] < KEY_LOOKUP_INTERVAL:
            raise WebhookThrottled(kid)
        _last_key_lookup[:] = [now]
        try:
            return self._call("/webhook_verification_key/get", {"key_id": kid})["key"]
        except PlaidApiError as e:  # Plaid doesn't know this kid: forged or garbled
            if len(_rejected_kids) >= REJECTED_KID_MAX:
                _rejected_kids.pop(next(iter(_rejected_kids)))  # drop the oldest
            _rejected_kids[kid] = now + REJECTED_KID_TTL
            raise WebhookRejected(f"unknown key id ({e.error_code})") from e

    # ---- sandbox (dev route only) --------------------------------------------------

    def sandbox_reset_login(self, access_token: str) -> None:
        """Puts the bank link into ITEM_LOGIN_REQUIRED; Plaid then sends an ITEM: ERROR webhook."""
        self._call("/sandbox/item/reset_login", {"access_token": access_token})

    def sandbox_fire_webhook(self, access_token: str, webhook_type: str, webhook_code: str) -> None:
        """Plaid sends this webhook to the bank link's URL. It doesn't change the link's real state."""
        self._call(
            "/sandbox/item/fire_webhook",
            {"access_token": access_token, "webhook_type": webhook_type, "webhook_code": webhook_code},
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


# ---- mapping webhooks to our events -----------------------------------------------------

# (webhook_type, webhook_code) → (our event type, plain-language summary)
WEBHOOK_TYPES: dict[tuple[str, str], tuple[str, str]] = {
    ("ITEM", "ERROR"): ("bank.item_error", "Bank connection needs attention"),
    ("ITEM", "USER_PERMISSION_REVOKED"): ("bank.access_revoked", "Customer revoked access to the bank"),
    ("ITEM", "USER_ACCOUNT_REVOKED"): ("bank.access_revoked", "Customer revoked access to a bank account"),
    ("ITEM", "LOGIN_REPAIRED"): ("bank.login_repaired", "Bank login repaired"),
    ("ITEM", "PENDING_DISCONNECT"): ("bank.pending_disconnect", "Bank connection will disconnect soon"),
    ("ITEM", "PENDING_EXPIRATION"): ("bank.pending_disconnect", "Bank connection will expire soon"),
    ("AUTH", "DEFAULT_UPDATE"): ("bank.numbers_changed", "Bank account or routing numbers changed"),
}


def webhook_event(
    payload: dict[str, Any], our_account_id: str, body_sha256: str, received: datetime
) -> NormalizedEvent:
    """Plaid sends no event id: an exact retry has the same body, so the body hash dedupes it."""
    wtype, code = str(payload.get("webhook_type", "")), str(payload.get("webhook_code", ""))
    kind, summary = WEBHOOK_TYPES.get((wtype, code), ("bank.notice", f"Plaid notice {wtype}: {code}"))
    error = payload.get("error") or {}
    fields = {
        "webhook_type": wtype,
        "webhook_code": code,
        "item_id": str(payload.get("item_id", "")),
        "error_code": str(error.get("error_code") or ""),
        "account_id": str(payload.get("account_id") or ""),
        "disconnect_time": str(payload.get("disconnect_time") or payload.get("consent_expiration_time") or ""),
    }
    if fields["error_code"]:
        summary += f" ({fields['error_code']})"
    return NormalizedEvent(
        our_account_id,
        SOURCE,
        f"{fields['item_id']}:{body_sha256}",
        kind,
        received,  # Plaid's payload has no event time
        summary,
        {k: v for k, v in fields.items() if v},
    )
