"""Simulation controls. Only mounted when ENABLE_DEV_ROUTES is true."""

from datetime import date
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter

from backend import services
from backend.api.schemas import DividendReportIn, EventOut, FirePlaidWebhookIn
from backend.auth import AnyUser, OpsUser
from backend.clock import business_date
from backend.config import get_settings
from backend.domain.orders import MODEL_PORTFOLIO
from backend.errors import ApiError
from backend.integrations import alpaca
from backend.integrations.custodian import Custodians
from backend.models import Account
from backend.money import ZERO, D
from backend.runtime import get_custodians, now, plaid_client, reset
from backend.store import DB


def _live_shares_before(c: Custodians, account: Account, symbol: str, ex_date: date) -> Decimal:
    """Shares of `symbol` bought live at Alpaca before the ex-date (they're entitled too)."""
    client = c.at_alpaca(account)
    if client is None:
        return ZERO
    total = ZERO
    for o in client.list_orders(account.broker_account_id):
        filled_at = alpaca.parse_ts(o.get("filled_at"))
        if o.get("symbol") == symbol and filled_at and business_date(filled_at) < ex_date:
            total += D(o.get("filled_qty") or "0")
    return total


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
def reset_demo(_: AnyUser) -> None:
    """Re-seed the demo data and the simulated custodian."""
    reset()


@router.post("/custodian/dividends", response_model=EventOut, status_code=201)
def report_dividend(body: DividendReportIn, _: OpsUser) -> EventOut:
    """Make the simulated custodian report a dividend (e.g. a late one for a closed month)."""
    symbol = body.symbol.upper()
    if symbol not in {sym for sym, _ in MODEL_PORTFOLIO}:
        raise ApiError(422, "unknown_symbol", f"{symbol} isn't in the model portfolio.")
    if body.pay_date < body.ex_date:
        raise ApiError(422, "invalid_dates", "Pay date must be on or after the ex-date.")
    try:
        rate = D(body.rate_per_share)
    except InvalidOperation:
        raise ApiError(422, "invalid_rate", "Enter the dividend per share, e.g. 0.205.") from None
    if not rate.is_finite() or rate <= 0:
        raise ApiError(422, "invalid_rate", "Dividend per share must be positive.")
    with DB.tx() as s:
        t = now()
        if body.ex_date > business_date(t):
            raise ApiError(422, "future_ex_date", "The ex-date can't be in the future.")
        c = get_custodians(s)
        account = next(iter(s.accounts.values()))
        # A custodian reports a given dividend once; reporting it again here would double-count it.
        if any(
            e.type == "dividend.reported"
            and e.payload.get("symbol") == symbol
            and e.payload.get("ex_date") == str(body.ex_date)
            for e in s.events.values()
        ):
            raise ApiError(
                409, "already_reported", f"A {symbol} dividend with ex-date {body.ex_date} was already reported."
            )
        act = c.sim.report_dividend(  # the Alpaca sandbox can't produce dividends: always simulated
            account.broker_account_id,
            symbol,
            body.ex_date,
            body.pay_date,
            rate,
            t,
            extra_shares=_live_shares_before(c, account, symbol, body.ex_date),
        )
        if act.net_amount <= 0:
            raise ApiError(422, "not_entitled", f"No {symbol} shares were held before {body.ex_date}.")
        services.sync(s, c, t)
        latest = max(s.events.values(), key=lambda e: (e.received_at, e.id))
        return EventOut.model_validate(latest)
