"""Use cases called by routes: the only place (with ingestion) that talks to integrations.

Each use case picks the custodian for the account: Alpaca when the account is live there,
otherwise the simulated custodian.
"""

import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from backend.clock import business_date
from backend.domain import funding, orders, reconciliation
from backend.domain.reconciliation import CustodianActivity
from backend.errors import ApiError
from backend.ingestion import ingest, poll_alpaca, poll_custodian
from backend.integrations import alpaca
from backend.integrations import plaid as plaid_api
from backend.integrations.custodian import Custodians
from backend.integrations.plaid import PlaidApiError, PlaidClient
from backend.models import OPEN_ORDER_STATUSES, Account, BankLink, ExternalEvent, Order, Transfer
from backend.money import ZERO, D
from backend.store import Store

log = logging.getLogger(__name__)

# The seeded demo bank (institution, account name, mask, source).
SIM_BANK = ("First Platypus Bank", "Simulated Checking", "0000", "simulated:plaid")


# Pages refresh several queries at once (portfolio, orders, history), each one syncing, and open
# orders refresh every 3 s. Asking Alpaca once per account per interval sees the same changes.
ALPACA_POLL_INTERVAL = timedelta(seconds=5)


def sync(s: Store, c: Custodians, now: datetime, *, fresh: bool = False) -> None:
    """Poll the custodians for every account (the polling integration, run on read). Alpaca is
    asked at most once per ALPACA_POLL_INTERVAL per account; `fresh` skips that wait, for paths
    that act on the result (invest, reconciliation)."""
    for account in s.accounts.values():
        s.lock_account(account.id)  # a concurrent sync finishes first, so its poll time is visible
        poll_custodian(s, c.sim, account, now)  # seeded history + simulated dividends
        if (client := c.at_alpaca(account)) and (fresh or not _polled_recently(s, account.id, now)):
            poll_alpaca(s, client, account, now)
            _refresh_bank_link(client, account)
            s.set_alpaca_polled(account.id, now)


def _polled_recently(s: Store, account_id: str, now: datetime) -> bool:
    last = s.alpaca_polled_at(account_id)
    return last is not None and timedelta(0) <= now - last < ALPACA_POLL_INTERVAL


PENDING_PLAID = "plaid_processor_pending"
PENDING_TEST_BANK = "alpaca_test_bank_pending"
PENDING = {PENDING_PLAID, PENDING_TEST_BANK}


def _test_bank_funding(rel: dict) -> str:
    return "alpaca_test_bank" if rel.get("status") == "APPROVED" else PENDING_TEST_BANK


def _refresh_bank_link(client: alpaca.AlpacaClient, account: Account) -> None:
    """Alpaca approves or rejects bank links asynchronously (for Plaid it checks that the bank
    owner's name matches the account holder). Only polled while a link is pending. A rejected
    Plaid link falls back to Alpaca's test bank, which then goes through its own approval."""
    bank = account.bank
    if bank is None or bank.funding not in PENDING or not bank.broker_relationship_id:
        return
    rel = next((r for r in client.list_ach_relationships(account.broker_account_id)
                if r["id"] == bank.broker_relationship_id), None)  # fmt: skip
    status = rel.get("status") if rel else "CANCELED"
    if status == "APPROVED":
        bank.funding = "plaid_processor" if bank.funding == PENDING_PLAID else "alpaca_test_bank"
    elif status in ("REJECTED", "CANCELED") and bank.funding == PENDING_PLAID:
        log.warning("Alpaca %s the Plaid bank link; falling back to Alpaca's test bank", status.lower())
        fallback = client.create_ach_relationship(account.broker_account_id, alpaca.TEST_BANK)
        bank.broker_relationship_id, bank.funding = fallback["id"], _test_bank_funding(fallback)
    elif status in ("REJECTED", "CANCELED"):
        log.error("Alpaca %s the test bank link; deposits stay unavailable until ops re-links", status.lower())


class BankConnectionLost(ApiError):
    """Plaid says the bank link is broken. Raised out of the deposit's transaction (which rolls
    back), so the route records the new status in a fresh one: see record_connection."""

    def __init__(self, bank_id: str, connection: str, error_code: str) -> None:
        super().__init__(409, "bank_needs_reconnect", _CONNECTION_MESSAGES[connection])
        self.bank_id, self.connection, self.error_code = bank_id, connection, error_code


_CONNECTION_MESSAGES = {
    plaid_api.NEEDS_RECONNECT: "Your bank connection needs to be refreshed. Reconnect your bank, then try again.",
    plaid_api.REVOKED: "Access to your bank was removed. Link a bank again to deposit from it.",
}


def _require_connection(bank: BankLink) -> None:
    if bank.connection != plaid_api.OK:
        raise ApiError(409, "bank_needs_reconnect", _CONNECTION_MESSAGES[bank.connection])


def deposit(
    s: Store, c: Custodians, account: Account, amount: Decimal, now: datetime, plaid: PlaidClient | None = None
) -> Transfer:
    s.lock_account(account.id)
    funding.validate_deposit(amount)
    bank = account.bank
    if plaid and bank and bank.source == plaid.source and bank.plaid_access_token and bank.plaid_account_id:
        _require_connection(bank)  # set by Plaid webhooks
        # Check the bank can cover it before asking the custodian to pull the money. This is also
        # the backstop for a missed webhook: an item error here marks the connection the same way.
        try:
            available = plaid.available_balance(bank.plaid_access_token, bank.plaid_account_id)
        except PlaidApiError as e:
            if e.is_item_error:
                raise BankConnectionLost(bank.id, plaid_api.connection_for(e.error_code), e.error_code) from e
            raise
        funding.check_bank_balance(amount, available)
    if client := c.live(account):
        if account.bank and account.bank.funding in PENDING:  # don't even ask Alpaca: we know it's not ready
            raise ApiError(409, "bank_not_ready", "Alpaca is still approving this bank, usually about a minute.")
        bank = client.active_ach_relationship(account.broker_account_id)
        resp = client.create_transfer(account.broker_account_id, amount, bank["id"])
        external_id, expected, source = resp["id"], now, alpaca.SOURCE  # sandbox ACH settles within minutes
    else:
        resp = c.sim.create_transfer(account.broker_account_id, amount, now)
        external_id, expected, source = resp["id"], resp["expected_settlement"], c.sim.source
    return funding.record_transfer(
        s,
        account_id=account.id,
        external_id=external_id,
        amount=amount,
        initiated_at=now,
        expected_settlement=expected,
        source=source,
    )


def link_bank(
    s: Store,
    c: Custodians,
    plaid: PlaidClient,
    account: Account,
    *,
    public_token: str,
    plaid_account_id: str | None,
    funding_mode: str,
    now: datetime,
) -> BankLink:
    """Plaid Link result → linked bank, and (when the account is live at Alpaca) the ACH
    relationship that lets Alpaca pull deposits from it."""
    s.lock_account(account.id)
    exchanged = plaid.exchange_public_token(public_token)
    access_token = exchanged["access_token"]
    details = plaid.account(access_token, plaid_account_id)
    chosen_account_id: str = details["account_id"]  # Link's choice, or the default checking account
    institution = plaid.institution_name(access_token)

    method, relationship_id = "simulated", None
    if c.alpaca is not None and c.at_alpaca(account) is None:
        # Alpaca is configured but points at a different account than the seeded one (e.g. the
        # server started before ALPACA_ACCOUNT_ID changed). Linking would silently stay simulated.
        raise ApiError(
            409,
            "custodian_account_mismatch",
            "The server's ALPACA_ACCOUNT_ID doesn't match this account. Restart the API and reset the demo data.",
        )
    if client := c.at_alpaca(account):
        status = client.get_account(account.broker_account_id).get("status")
        if status != "ACTIVE":
            raise ApiError(
                409,
                "custodian_account_inactive",
                f"The demo's Alpaca account is {status}. Re-run alpaca_setup (the Alpaca dashboard's "
                "'Populate/Reset sandbox' closes accounts).",
            )
        method, relationship_id = _connect_funding(
            client, plaid, account.broker_account_id, access_token, chosen_account_id, funding_mode
        )

    bank = account.bank
    if bank is None:
        bank = BankLink(s.next_id("BL"), account.id, institution, "", "", plaid.source, now)
        s.add(bank)
    bank.institution, bank.account_name, bank.mask = (
        institution,
        details.get("name") or "Account",
        details.get("mask") or "",
    )
    bank.source, bank.created_at = plaid.source, now
    bank.plaid_item_id, bank.plaid_account_id, bank.plaid_access_token = (
        exchanged["item_id"],
        chosen_account_id,
        access_token,
    )
    bank.broker_relationship_id, bank.funding = relationship_id, method
    bank.connection, bank.connection_error, bank.disconnect_at = plaid_api.OK, None, None  # a fresh link
    s.session.flush()
    s.session.refresh(account)
    return bank


# ---- bank connection (Plaid webhooks) ---------------------------------------------------


def bank_by_item(s: Store, item_id: str) -> BankLink | None:
    return s.session.scalar(select(BankLink).where(BankLink.plaid_item_id == item_id))


def handle_plaid_webhook(
    s: Store, plaid: PlaidClient, payload: dict[str, Any], body_sha256: str, now: datetime
) -> ExternalEvent | None:
    """A verified Plaid webhook → event recorded (deduped) → connection status re-read from Plaid.
    Returns None for a bank link we don't know (e.g. linked before a demo reset)."""
    bank = bank_by_item(s, str(payload.get("item_id", "")))
    if bank is None:
        return None
    s.lock_account(bank.account_id)
    ev, _ = ingest(s, plaid_api.webhook_event(payload, bank.account_id, body_sha256, now), now)
    # Re-read even for a repeat delivery: harmless, and an identical later webhook (a second login
    # error after a repair) has the same body hash, so it must not be skipped.
    refresh_connection(s, plaid, bank, now, payload)
    return ev


def refresh_connection(
    s: Store, plaid: PlaidClient, bank: BankLink, now: datetime, payload: dict[str, Any] | None = None
) -> BankLink:
    """Set the bank connection from Plaid's current answer, never from the order webhooks arrived
    in. Revocation is the exception: it's final for this bank link, so the webhook alone sets it
    and only linking a bank again clears it."""
    if bank.plaid_access_token is None or bank.connection == plaid_api.REVOKED:
        return bank
    payload = payload or {}
    code = str(payload.get("webhook_code", ""))
    revoked_account = code == "USER_ACCOUNT_REVOKED" and payload.get("account_id") == bank.plaid_account_id
    if code == "USER_PERMISSION_REVOKED" or revoked_account:
        bank.connection, bank.connection_error = plaid_api.REVOKED, code
    else:
        error = plaid.item_error(bank.plaid_access_token)
        bank.connection, bank.connection_error = plaid_api.connection_for(error), error
    if code in ("PENDING_DISCONNECT", "PENDING_EXPIRATION"):
        # Plaid says about 7 days out; use its time when the payload has one.
        when = plaid_api.parse_when(payload.get("disconnect_time") or payload.get("consent_expiration_time"))
        bank.disconnect_at = when or now + timedelta(days=7)
    s.session.flush()
    return bank


def record_connection(s: Store, lost: BankConnectionLost) -> None:
    """The deposit backstop's status change, written in its own transaction."""
    bank = s.session.get(BankLink, lost.bank_id)
    if bank is not None and bank.connection != plaid_api.REVOKED:
        bank.connection, bank.connection_error = lost.connection, lost.error_code
        s.session.flush()


def reconnected(s: Store, plaid: PlaidClient, account: Account, now: datetime) -> BankLink:
    """After Link update mode succeeds: same access token, so just re-read the bank link."""
    s.lock_account(account.id)
    bank = account.bank
    if bank is None or bank.plaid_access_token is None:
        raise ApiError(409, "no_plaid_bank", "There's no Plaid-linked bank to reconnect.")
    if bank.connection == plaid_api.REVOKED:
        raise ApiError(409, "bank_revoked", _CONNECTION_MESSAGES[plaid_api.REVOKED])
    refresh_connection(s, plaid, bank, now)
    if bank.connection == plaid_api.OK:
        bank.disconnect_at = None  # update mode renews the connection
    s.session.flush()
    return bank


def _connect_funding(
    client: alpaca.AlpacaClient, plaid: PlaidClient, aid: str, access_token: str, plaid_account_id: str, mode: str
) -> tuple[str, str]:
    """Alpaca allows one active ACH relationship per account, so linking replaces it.
    Plaid's processor token is created first: if that fails, nothing at Alpaca has changed."""
    current = [r for r in client.list_ach_relationships(aid) if r.get("status") in alpaca.LIVE_RELATIONSHIP]
    if mode == "alpaca_direct":
        rel = current[0] if current else client.create_ach_relationship(aid, alpaca.TEST_BANK)
        return _test_bank_funding(rel), rel["id"]
    token = plaid.processor_token(access_token, plaid_account_id)
    for r in current:
        client.delete_ach_relationship(aid, r["id"])
    try:
        rel = client.create_ach_relationship(aid, {"processor_token": token})
        return ("plaid_processor" if rel.get("status") == "APPROVED" else PENDING_PLAID), rel["id"]
    except ApiError:
        log.warning("Alpaca rejected the Plaid processor token; falling back to Alpaca's test bank")
        fallback = client.create_ach_relationship(aid, alpaca.TEST_BANK)
        return _test_bank_funding(fallback), fallback["id"]


def live_available_cash(s: Store, client: alpaca.AlpacaClient, account: Account) -> Decimal:
    """Cash Alpaca actually holds for this account, minus our open live orders. Simulated history
    cash lives on the simulated custodian, so live orders can only spend this."""
    held = D(client.trading_account(account.broker_account_id)["cash"])
    reserved = sum(
        (o.notional for o in s.orders.values()
         if o.account_id == account.id and o.source == alpaca.SOURCE and o.status in OPEN_ORDER_STATUSES),
        ZERO,
    )  # fmt: skip
    return held - reserved


def use_simulated_bank(s: Store, account: Account, now: datetime) -> BankLink:
    """Switch funding back to the simulated bank: new deposits and orders run on the simulated
    custodian. Anything already in flight at Alpaca keeps being polled and reconciled."""
    bank = account.bank
    if bank is None:
        bank = BankLink(s.next_id("BL"), account.id, "", "", "", "", now)
        s.add(bank)
    bank.institution, bank.account_name, bank.mask, bank.source = SIM_BANK
    bank.plaid_item_id = bank.plaid_account_id = bank.plaid_access_token = bank.broker_relationship_id = None
    bank.funding, bank.created_at = "simulated", now
    bank.connection, bank.connection_error, bank.disconnect_at = plaid_api.OK, None, None
    s.session.flush()
    s.session.refresh(account)
    return bank


def invest(
    s: Store, c: Custodians, account: Account, amount: Decimal, now: datetime, idempotency_key: str | None = None
) -> list[Order]:
    s.lock_account(account.id)  # two concurrent invests can't both pass the cash check
    client = c.live(account)
    if client and amount > (live := live_available_cash(s, client, account)):
        raise ApiError(
            422,
            "insufficient_live_cash",
            f"Only ${max(live, ZERO):,.2f} is held at Alpaca (live). Deposit from your Plaid bank first, "
            "or switch to the simulated bank to invest the simulated balance.",
        )
    placed = orders.create_orders(
        s,
        account.id,
        amount,
        now,
        client.source if client else c.sim.source,
        idempotency_key,
        orders.model(account.model_id).weights,  # the account's current model; holdings aren't rebalanced
    )
    for o in placed:
        if client:
            resp = client.submit_order(account.broker_account_id, o.symbol, o.notional, o.client_order_id)
        else:
            resp = c.sim.submit_order(account.broker_account_id, o.symbol, o.notional, o.client_order_id, now)
        orders.mark_submitted(o, resp["id"])
    return placed


def import_custodian_activity(
    s: Store, c: Custodians, account: Account, activity_id: str, now: datetime
) -> ExternalEvent:
    """A custodian activity we never got an event for (we only poll what we're waiting on, so a
    deposit Alpaca accepted right before we crashed is never polled). Fetch it, normalize it and
    ingest it like any polled event; it lands in review because nothing of ours matches it."""
    s.lock_account(account.id)
    client = c.at_alpaca(account)
    if client is None:
        raise ApiError(
            409, "custodian_not_live", "Only Alpaca activity can be imported; the simulated feed is complete."
        )
    aid = account.broker_account_id
    n = None
    if t := next((t for t in client.list_transfers(aid) if t.get("id") == activity_id), None):
        n = alpaca.transfer_event(t, account.id)
    elif o := next((o for o in client.list_orders(aid) if o.get("id") == activity_id), None):
        n = alpaca.order_event(o, account.id)
    if n is None:
        raise ApiError(404, "activity_not_found", f"Alpaca has no completed activity {activity_id} for this account.")
    ev, _ = ingest(s, n, now)
    return ev


_LABELS = {"CSD": "Deposit", "FILL": "Buy", "DIV": "Dividend"}


def _label(kind: str, symbol: str | None, day: date | None, amount: Decimal, where: str) -> str:
    parts = [kind, symbol, str(day) if day else None, f"(${abs(amount):,.2f})", f"· {where}"]  # display only
    return " ".join(p for p in parts if p)


def reconcile(s: Store, c: Custodians, account: Account, now: datetime) -> list[reconciliation.Item]:
    """Our ledger vs the custodians' own records. With Alpaca live, the custodian side is the
    simulated history plus Alpaca's real cash, positions, completed transfers and fills."""
    snap = c.sim.account_snapshot(account.broker_account_id, now)
    cash, positions = snap["cash"], dict(snap["positions"])
    acts = [
        CustodianActivity(
            a.id,
            _label(_LABELS[a.type], a.symbol, business_date(a.occurred_at), a.net_amount, "simulated"),
            a.net_amount,
        )
        for a in c.sim.activities(account.broker_account_id, now)
    ]

    if client := c.at_alpaca(account):
        aid = account.broker_account_id

        def this_run(record: dict) -> bool:
            """False for transfers and orders from before the last demo reset, which swept them out."""
            created = alpaca.parse_ts(record.get("created_at"))
            return account.live_since is None or created is None or created >= account.live_since

        cash += D(client.trading_account(aid)["cash"])
        for p in client.positions(aid):
            positions[p["symbol"]] = positions.get(p["symbol"], ZERO) + D(p["qty"])
        for t in filter(this_run, client.list_transfers(aid)):
            if t.get("status") == "COMPLETE" and t.get("direction") == "INCOMING":
                day = alpaca.parse_ts(t.get("updated_at"))
                amount = D(t["amount"])
                label = _label("Deposit", None, day and business_date(day), amount, "Alpaca")
                acts.append(CustodianActivity(t["id"], label, amount))
        for o in filter(this_run, client.list_orders(aid)):
            if D(o.get("filled_qty") or "0") > 0:
                day = alpaca.parse_ts(o.get("filled_at"))
                cost = alpaca.fill_cost(o)
                label = _label("Buy", o["symbol"], day and business_date(day), cost, "Alpaca")
                acts.append(CustodianActivity(o["id"], label, -cost))

    return reconciliation.reconcile(
        s,
        account.id,
        as_of=business_date(now),
        custodian_cash=cash,
        custodian_positions=positions,
        custodian_activities=acts,
    )
