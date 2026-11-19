"""Simulation controls. Only mounted when ENABLE_DEV_ROUTES is true."""

from fastapi import APIRouter

from backend import services
from backend.api.schemas import DividendReportIn, EventOut
from backend.auth import AnyUser, OpsUser
from backend.errors import ApiError
from backend.money import D
from backend.runtime import get_broker, now, reset
from backend.store import DB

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
        broker = get_broker(s)
        account = next(iter(s.accounts.values()))
        broker.report_dividend(
            account.broker_account_id, body.symbol.upper(), body.ex_date, body.pay_date, D(body.rate_per_share), t
        )
        services.sync(s, broker, t)
        latest = max(s.events.values(), key=lambda e: (e.received_at, e.id))
        return EventOut.model_validate(latest)
