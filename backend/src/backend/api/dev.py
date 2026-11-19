"""Simulation controls. Only mounted when ENABLE_DEV_ROUTES is true."""

from fastapi import APIRouter

from backend.api.schemas import FirePlaidWebhookIn
from backend.auth import OpsUser
from backend.config import get_settings
from backend.errors import ApiError
from backend.runtime import plaid_client, reset
from backend.store import DB

router = APIRouter(prefix="/api/dev", tags=["dev (simulation)"])


@router.post("/plaid/webhook", status_code=202)
def fire_plaid_webhook(body: FirePlaidWebhookIn, _: OpsUser) -> dict[str, str]:
    """Ask the Plaid sandbox to send a webhook for the customer's bank link. Plaid then calls our real
    receiver (/api/webhooks/plaid), so the signature check runs end to end. ITEM_LOGIN_REQUIRED really
    breaks the login (reset_login); the others only send the webhook, so a re-read still decides."""
    plaid, url = plaid_client(), get_settings().plaid_webhook_url
    if plaid is None:
        raise ApiError(503, "plaid_not_configured", "Plaid isn't configured on this server.")
    if not url:
        raise ApiError(409, "webhooks_off", "Set PLAID_WEBHOOK_URL so Plaid knows where to send webhooks.")
    with DB.tx() as s:
        account = next(iter(s.accounts.values()))
        token = account.bank.plaid_access_token if account.bank else None
    if token is None:
        raise ApiError(409, "no_plaid_bank", "Link a Plaid bank as the customer first.")
    if body.code == "ITEM_LOGIN_REQUIRED":
        plaid.sandbox_reset_login(token)
    else:
        plaid.sandbox_fire_webhook(token, "ITEM", body.code)
    return {"status": "requested", "code": body.code, "webhook_url": url}


@router.post("/reset", status_code=204)
def reset_demo(_: OpsUser) -> None:
    """Re-seed the demo data and empty the live Alpaca sandbox account. Ops only: it wipes everything."""
    reset()
