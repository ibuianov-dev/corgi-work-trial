"""Inbound webhooks. No cookie and no role check: the provider's signature is the authentication.

POST /api/webhooks/plaid. Plaid retries anything but a 2xx (except most 4xx) for up to 24 h and
gives up on a reply slower than 10 s, so: verify → one transaction → 200. See backend/AGENTS.md.
"""

import hashlib
import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from backend import services
from backend.errors import ApiError
from backend.integrations.plaid import WebhookRejected, WebhookThrottled
from backend.runtime import call_logger, now, plaid_client
from backend.store import DB

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])
_log_in = call_logger("plaid", direction="in")
ENDPOINT = "/api/webhooks/plaid"


def _summary(payload: dict[str, Any]) -> dict[str, Any]:
    """What goes in the evidence log: what Plaid said, never the JWT or any token."""
    error = payload.get("error") or {}
    return {
        "webhook_type": payload.get("webhook_type"),
        "webhook_code": payload.get("webhook_code"),
        "item_id": payload.get("item_id"),
        "error_code": error.get("error_code"),
        "environment": payload.get("environment"),
    }


RETRY_AFTER_SECONDS = 30


@router.post("/plaid", response_model=None)
async def plaid_webhook(request: Request) -> dict[str, str] | JSONResponse:
    body = await request.body()  # the exact bytes Plaid signed; never re-serialize before hashing
    token = request.headers.get("plaid-verification")
    try:
        return await run_in_threadpool(_handle_plaid, body, token)
    except WebhookThrottled:  # Plaid honors Retry-After on a 429 and sends the webhook again
        return JSONResponse(
            {"error": {"code": "key_lookup_throttled", "message": "Try again shortly."}},
            status_code=429,
            headers={"Retry-After": str(RETRY_AFTER_SECONDS)},
        )


def _handle_plaid(body: bytes, token: str | None) -> dict[str, str]:
    plaid = plaid_client()
    if plaid is None:  # 5xx: Plaid retries once we're configured
        raise ApiError(503, "plaid_not_configured", "Plaid isn't configured on this server.")
    t = now()
    try:
        plaid.verify_webhook(body, token, t)
    except WebhookRejected as e:
        _log_in("POST", ENDPOINT, 401, {"verified": False, "reason": str(e)})
        raise ApiError(401, "invalid_signature", "Webhook signature check failed.") from None
    except WebhookThrottled:
        _log_in("POST", ENDPOINT, 429, {"verified": False, "reason": "unknown key id; lookup throttled"})
        raise
    try:
        payload = json.loads(body)
        if not isinstance(payload, dict):
            raise ValueError("not an object")
    except ValueError:
        _log_in("POST", ENDPOINT, 400, {"verified": True, "reason": "body is not a JSON object"})
        raise ApiError(400, "invalid_body", "Webhook body must be a JSON object.") from None

    sha = hashlib.sha256(body).hexdigest()
    try:
        with DB.tx() as s:
            ev = services.handle_plaid_webhook(s, plaid, payload, sha, t)
            result = {"status": "ignored"} if ev is None else {"status": "ok", "event_id": ev.id}
    except Exception as e:  # our failure: answer 5xx so Plaid retries
        _log_in("POST", ENDPOINT, 500, {"verified": True, **_summary(payload), "error": type(e).__name__})
        raise
    note = {"note": "unknown item (e.g. linked before a demo reset)"} if ev is None else {"event_id": ev.id}
    _log_in("POST", ENDPOINT, 200, {"verified": True, **_summary(payload), **note})
    return result
