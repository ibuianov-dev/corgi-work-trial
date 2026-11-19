"""Simulation controls. Only mounted when ENABLE_DEV_ROUTES is true."""

from datetime import date
from decimal import Decimal

from fastapi import APIRouter

from backend import services
from backend.api.schemas import DividendReportIn, EventOut
from backend.auth import AnyUser, OpsUser
from backend.clock import business_date
from backend.errors import ApiError
from backend.integrations import alpaca
from backend.integrations.custodian import Custodians
from backend.models import Account
from backend.money import ZERO, D
from backend.runtime import get_custodians, now, reset
from backend.store import DB


def _live_shares_before(c: Custodians, account: Account, symbol: str, ex_date: date) -> Decimal:
    """Shares of `symbol` bought live at Alpaca before the ex-date (they're entitled too)."""
    client = c.live(account)
    if client is None:
        return ZERO
    total = ZERO
    for o in client.list_orders(account.broker_account_id):
        filled_at = alpaca.parse_ts(o.get("filled_at"))
        if o.get("symbol") == symbol and filled_at and business_date(filled_at) < ex_date:
            total += D(o.get("filled_qty") or "0")
    return total


router = APIRouter(prefix="/api/dev", tags=["dev (simulation)"])


@router.post("/reset", status_code=204)
def reset_demo(_: AnyUser) -> None:
    """Re-seed the demo data and the simulated custodian."""
    reset()


@router.post("/custodian/dividends", response_model=EventOut, status_code=201)
def report_dividend(body: DividendReportIn, _: OpsUser) -> EventOut:
    """Make the simulated custodian report a dividend (e.g. a late one for a closed month)."""
    if body.pay_date < body.ex_date:
        raise ApiError(422, "invalid_dates", "Pay date must be on or after the ex-date.")
    with DB.tx() as s:
        t = now()
        c = get_custodians(s)
        symbol = body.symbol.upper()
        account = next(iter(s.accounts.values()))
        c.sim.report_dividend(  # the Alpaca sandbox can't produce dividends: always simulated
            account.broker_account_id,
            symbol,
            body.ex_date,
            body.pay_date,
            D(body.rate_per_share),
            t,
            extra_shares=_live_shares_before(c, account, symbol, body.ex_date),
        )
        services.sync(s, c, t)
        latest = max(s.events.values(), key=lambda e: (e.received_at, e.id))
        return EventOut.model_validate(latest)
