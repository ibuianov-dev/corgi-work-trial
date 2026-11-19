"""Bank linking with Plaid (sandbox)."""

from fastapi import APIRouter

from backend import services
from backend.api.schemas import BankLinkOut, LinkTokenOut, PlaidExchangeIn
from backend.auth import CustomerUser, own_account
from backend.config import get_settings
from backend.errors import ApiError
from backend.integrations.plaid import PlaidClient
from backend.runtime import get_custodians, now, plaid_client
from backend.store import DB

router = APIRouter(prefix="/api/plaid", tags=["bank linking"])


def _plaid() -> PlaidClient:
    client = plaid_client()
    if client is None:
        raise ApiError(503, "plaid_not_configured", "Bank linking isn't configured on this server.")
    return client


@router.post("/link-token", response_model=LinkTokenOut)
def create_link_token(user: CustomerUser) -> LinkTokenOut:
    """Short-lived token the browser uses to open Plaid Link."""
    data = _plaid().create_link_token(user.id)
    return LinkTokenOut(link_token=data["link_token"], expiration=data["expiration"])


@router.post("/exchange", response_model=BankLinkOut)
def exchange(body: PlaidExchangeIn, user: CustomerUser) -> BankLinkOut:
    """Link's public token → our linked bank (+ Alpaca ACH relationship when live).
    The access token stays on the server; the browser only ever sees the public token."""
    plaid = _plaid()
    with DB.tx() as s:
        account = own_account(s, user)
        bank = services.link_bank(
            s,
            get_custodians(s),
            plaid,
            account,
            public_token=body.public_token,
            plaid_account_id=body.account_id,
            funding_mode=get_settings().funding_mode,
            now=now(),
        )
        return BankLinkOut.model_validate(bank)
