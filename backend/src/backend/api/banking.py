"""Funding source: a Plaid-linked bank (live: Alpaca + Plaid sandboxes) or the simulated bank."""

from fastapi import APIRouter

from backend import services
from backend.api.schemas import BankLinkOut, LinkTokenIn, LinkTokenOut, PlaidExchangeIn
from backend.auth import CustomerUser, own_account
from backend.config import get_settings
from backend.errors import ApiError
from backend.integrations.plaid import PlaidClient
from backend.runtime import get_custodians, now, plaid_client
from backend.store import DB

router = APIRouter(prefix="/api", tags=["bank linking"])


def _plaid() -> PlaidClient:
    client = plaid_client()
    if client is None:
        raise ApiError(503, "plaid_not_configured", "Bank linking isn't configured on this server.")
    return client


@router.post("/plaid/link-token", response_model=LinkTokenOut)
def create_link_token(user: CustomerUser, body: LinkTokenIn | None = None) -> LinkTokenOut:
    """Short-lived token the browser uses to open Plaid Link. With `update`, Link opens in update
    mode for the current bank link (reconnect). New links get our webhook URL when one is set."""
    plaid = _plaid()
    access_token = None
    if body and body.update:
        with DB.tx() as s:
            bank = own_account(s, user).bank
            if bank is None or bank.plaid_access_token is None:
                raise ApiError(409, "no_plaid_bank", "There's no Plaid-linked bank to reconnect.")
            access_token = bank.plaid_access_token
    data = plaid.create_link_token(user.id, webhook=get_settings().plaid_webhook_url or None, access_token=access_token)
    return LinkTokenOut(link_token=data["link_token"], expiration=data["expiration"])


@router.post("/plaid/exchange", response_model=BankLinkOut)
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


@router.post("/plaid/reconnected", response_model=BankLinkOut)
def reconnected(user: CustomerUser) -> BankLinkOut:
    """Link update mode finished: re-read the bank link from Plaid (no token exchange needed)."""
    plaid = _plaid()
    with DB.tx() as s:
        return BankLinkOut.model_validate(services.reconnected(s, plaid, own_account(s, user), now()))


@router.post("/bank/simulated", response_model=BankLinkOut)
def use_simulated_bank(user: CustomerUser) -> BankLinkOut:
    """Fund from the simulated bank: new deposits and orders run on the simulated custodian."""
    with DB.tx() as s:
        return BankLinkOut.model_validate(services.use_simulated_bank(s, own_account(s, user), now()))
