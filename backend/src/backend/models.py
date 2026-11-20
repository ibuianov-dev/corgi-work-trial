"""Domain records = Postgres tables (SQLAlchemy 2, mapped as dataclasses).

Money NUMERIC(18,2), quantities NUMERIC(18,9), prices NUMERIC(18,6), returns NUMERIC(12,8).
Ledger entries mix USD and shares in one NUMERIC(18,9) column; a CHECK keeps USD amounts
to whole cents, and they are read back at 2 dp.
"""

import datetime as dt
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from sqlalchemy import (
    ARRAY,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    event,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, MappedAsDataclass, mapped_column, relationship

Role = Literal["customer", "ops"]
OrderStatus = Literal["new", "accepted", "partially_filled", "filled", "canceled", "rejected"]
OPEN_ORDER_STATUSES: tuple[OrderStatus, ...] = ("new", "accepted", "partially_filled")
OriginType = Literal["external_event", "order_fill", "correction"]

CASH = Numeric(18, 2)
QTY = Numeric(18, 9)
PRICE = Numeric(18, 6)
RATIO = Numeric(12, 8)
TS = DateTime(timezone=True)
CENT = Decimal("0.01")


class Base(MappedAsDataclass, DeclarativeBase):
    pass


# ---- identity --------------------------------------------------------------------------


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(16))
    password_hash: Mapped[str] = mapped_column(Text, repr=False)
    __table_args__ = (CheckConstraint("role in ('customer', 'ops')", name="ck_users_role"),)


class BankLink(Base):
    """The customer's linked bank (one per account; re-linking replaces it). Raw tokens never go in logs."""

    __tablename__ = "bank_links"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    institution: Mapped[str] = mapped_column(String(120))
    account_name: Mapped[str] = mapped_column(String(120))
    mask: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[dt.datetime] = mapped_column(TS)
    plaid_item_id: Mapped[str | None] = mapped_column(String(128), default=None)
    plaid_account_id: Mapped[str | None] = mapped_column(String(128), default=None)
    # Sandbox: stored as-is, never logged or sent to the browser. Production: encrypt at rest (KMS).
    plaid_access_token: Mapped[str | None] = mapped_column(Text, default=None, repr=False)
    broker_relationship_id: Mapped[str | None] = mapped_column(String(64), default=None)  # Alpaca ACH relationship
    funding: Mapped[str] = mapped_column(
        String(32), default="simulated"
    )  # plaid_processor(_pending) | alpaca_test_bank | simulated
    # Bank connection, set by Plaid webhooks (and the per-deposit balance check). Plaid deposits need "ok".
    connection: Mapped[str] = mapped_column(String(16), default="ok")  # ok | needs_reconnect | revoked
    connection_error: Mapped[str | None] = mapped_column(String(64), default=None)  # Plaid's error code
    disconnect_at: Mapped[dt.datetime | None] = mapped_column(TS, default=None)  # PENDING_DISCONNECT warning
    __table_args__ = (
        CheckConstraint("connection in ('ok', 'needs_reconnect', 'revoked')", name="ck_bank_links_connection"),
    )


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), unique=True)  # one account per customer
    broker_account_id: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(String(16))
    # The model portfolio new investments follow (domain/orders.MODELS). Changing it doesn't rebalance.
    model_id: Mapped[str] = mapped_column(String(32), default="balanced", server_default="balanced")
    # Set by a demo reset. The reused Alpaca sandbox account keeps every past transfer and fill;
    # reconciliation ignores the ones created before this, since the reset swept them out.
    live_since: Mapped[dt.datetime | None] = mapped_column(TS, default=None)
    bank: Mapped[BankLink | None] = relationship(viewonly=True, lazy="joined", init=False, repr=False)

    def bank_label(self) -> str:
        """e.g. "Simulated Checking ••0000"; safe when no bank is linked."""
        return f"{self.bank.account_name} ••{self.bank.mask}" if self.bank else "your bank"


# ---- market data -----------------------------------------------------------------------


class Price(Base):
    """Documented price table (simulated, fixed for the trial)."""

    __tablename__ = "prices"
    symbol: Mapped[str] = mapped_column(String(16), primary_key=True)
    date: Mapped[dt.date] = mapped_column(Date, primary_key=True)
    close: Mapped[Decimal] = mapped_column(PRICE)
    source: Mapped[str] = mapped_column(String(64))
    __table_args__ = (CheckConstraint("close > 0", name="ck_prices_positive"),)


# ---- money movement --------------------------------------------------------------------


class Transfer(Base):
    __tablename__ = "transfers"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    external_id: Mapped[str] = mapped_column(String(64), unique=True)  # custodian transfer id
    amount: Mapped[Decimal] = mapped_column(CASH)
    status: Mapped[str] = mapped_column(String(16))
    initiated_at: Mapped[dt.datetime] = mapped_column(TS)
    available_from: Mapped[dt.date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(64))
    settled_at: Mapped[dt.datetime | None] = mapped_column(TS, default=None)
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_transfers_positive"),
        CheckConstraint("status in ('pending', 'settled', 'failed')", name="ck_transfers_status"),
    )


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    client_order_id: Mapped[str] = mapped_column(String(64), unique=True)  # idempotency key sent to custodian
    symbol: Mapped[str] = mapped_column(String(16))
    notional: Mapped[Decimal] = mapped_column(CASH)
    status: Mapped[str] = mapped_column(String(24))
    submitted_at: Mapped[dt.datetime] = mapped_column(TS)
    source: Mapped[str] = mapped_column(String(64))
    broker_order_id: Mapped[str | None] = mapped_column(String(64), unique=True, default=None)
    filled_qty: Mapped[Decimal | None] = mapped_column(QTY, default=None)
    filled_avg_price: Mapped[Decimal | None] = mapped_column(PRICE, default=None)
    filled_at: Mapped[dt.datetime | None] = mapped_column(TS, default=None)
    journal_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_journals.id"), default=None)
    __table_args__ = (
        CheckConstraint("notional >= 1", name="ck_orders_min_notional"),
        CheckConstraint(
            "status in ('new', 'accepted', 'partially_filled', 'filled', 'canceled', 'rejected')",
            name="ck_orders_status",
        ),
    )


# ---- ingestion -------------------------------------------------------------------------


@dataclass
class NormalizedEvent:
    """An external payload mapped to our own event shape at the integration boundary (not stored)."""

    account_id: str
    source: str
    external_id: str
    type: str
    occurred_at: dt.datetime
    summary: str
    payload: dict[str, str]


class ExternalEvent(Base):
    __tablename__ = "external_events"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    external_id: Mapped[str] = mapped_column(String(128))
    type: Mapped[str] = mapped_column(String(64))
    summary: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    occurred_at: Mapped[dt.datetime] = mapped_column(TS)
    received_at: Mapped[dt.datetime] = mapped_column(TS)
    status: Mapped[str] = mapped_column(String(24), default="received")
    deliveries: Mapped[int] = mapped_column(Integer, default=1)
    journal_ids: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default_factory=list)
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_events_source_external_id"),  # dedupe
        CheckConstraint("status in ('received', 'processed', 'pending_review', 'dismissed')", name="ck_events_status"),
    )


class SyncCursor(Base):
    """Last time we polled the custodians for an account: the simulated one (the cursor for its
    activity feed) and Alpaca (to poll it at most once per interval, see services.sync)."""

    __tablename__ = "sync_cursors"
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), primary_key=True)
    polled_at: Mapped[dt.datetime] = mapped_column(TS)
    alpaca_polled_at: Mapped[dt.datetime | None] = mapped_column(TS, default=None)


# ---- ledger (append-only) --------------------------------------------------------------


class Entry(Base):
    __tablename__ = "ledger_entries"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, init=False)
    journal_id: Mapped[str] = mapped_column(ForeignKey("ledger_journals.id"), index=True, init=False)
    account: Mapped[str] = mapped_column(String(32))
    unit: Mapped[str] = mapped_column(String(16))
    amount: Mapped[Decimal] = mapped_column(QTY)
    __table_args__ = (
        CheckConstraint(
            "account in ('customer_cash', 'customer_holdings', 'custodian_clearing', 'dividend_income', 'deposits')",
            name="ck_entries_account",
        ),
        CheckConstraint("amount <> 0", name="ck_entries_nonzero"),
        CheckConstraint("unit <> 'USD' or amount = round(amount, 2)", name="ck_entries_usd_cents"),
        Index("ix_entries_account_unit", "account", "unit"),
    )


@event.listens_for(Entry, "load")
def _usd_at_two_dp(entry: Entry, _context: Any) -> None:
    """USD entries are whole cents (CHECK above), so this only drops trailing zeros: lossless."""
    if entry.unit == "USD":
        entry.amount = entry.amount.quantize(CENT)


class Journal(Base):
    __tablename__ = "ledger_journals"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    kind: Mapped[str] = mapped_column(String(48))
    effective_date: Mapped[dt.date] = mapped_column(Date)  # business date
    posted_at: Mapped[dt.datetime] = mapped_column(TS)  # when we recorded it
    origin_type: Mapped[str] = mapped_column(String(24))
    origin_id: Mapped[str] = mapped_column(String(32))
    created_by: Mapped[str] = mapped_column(String(254))
    memo: Mapped[str] = mapped_column(Text)
    entries: Mapped[list[Entry]] = relationship(default_factory=list, lazy="selectin", order_by=Entry.id, cascade="all")
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    reverses_journal_id: Mapped[str | None] = mapped_column(ForeignKey("ledger_journals.id"), unique=True, default=None)
    external_ref: Mapped[str | None] = mapped_column(String(128), index=True, default=None)  # custodian activity
    meta: Mapped[dict[str, str]] = mapped_column(JSONB, default_factory=dict)
    __table_args__ = (
        CheckConstraint("origin_type in ('external_event', 'order_fill', 'correction')", name="ck_journals_origin"),
        # One fill journal per order, enforced by the database too.
        Index(
            "uq_journals_one_fill_per_order",
            "origin_id",
            unique=True,
            postgresql_where=text("origin_type = 'order_fill'"),
        ),
        Index("ix_journals_account_effective", "account_id", "effective_date"),
    )


# ---- statements & corrections ----------------------------------------------------------


class Correction(Base):
    __tablename__ = "corrections"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"), index=True)
    type: Mapped[str] = mapped_column(String(32))  # late_dividend | accepted_* | dismissed | reversal
    created_by: Mapped[str] = mapped_column(String(254))
    created_at: Mapped[dt.datetime] = mapped_column(TS)
    reason: Mapped[str] = mapped_column(Text)
    # The external event it resolves; None for a journal reversal started from the ledger.
    event_id: Mapped[str | None] = mapped_column(ForeignKey("external_events.id"), default=None)
    journal_ids: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default_factory=list)
    statement_changes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default_factory=list)
    __table_args__ = (CheckConstraint("length(trim(reason)) > 0", name="ck_corrections_reason"),)


class StatementVersion(Base):
    """Immutable once written, except first_viewed_at (set once, when the customer first opens it)."""

    __tablename__ = "statements"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[str] = mapped_column(ForeignKey("accounts.id"))
    period: Mapped[str] = mapped_column(String(7))  # "2026-10"
    version: Mapped[int] = mapped_column(Integer)
    return_ratio: Mapped[Decimal | None] = mapped_column(RATIO)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSONB)  # frozen snapshot; decimals stored as strings
    computed_at: Mapped[dt.datetime] = mapped_column(TS)
    first_viewed_at: Mapped[dt.datetime | None] = mapped_column(TS, default=None)
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("statements.id"), unique=True, default=None)
    correction_id: Mapped[str | None] = mapped_column(ForeignKey("corrections.id"), default=None)
    __table_args__ = (UniqueConstraint("account_id", "period", "version", name="uq_statements_version"),)


# ---- infrastructure --------------------------------------------------------------------


class IdCounter(Base):
    """Readable ids (J-1001, E-6), incremented under a row lock inside the request transaction."""

    __tablename__ = "id_counters"
    prefix: Mapped[str] = mapped_column(String(8), primary_key=True)
    value: Mapped[int] = mapped_column(Integer)


class IdempotencyKey(Base):
    """One row per (user, Idempotency-Key): the request it was used for and the response sent.
    Written in the same transaction as the money movement, so they commit or roll back together."""

    __tablename__ = "idempotency_keys"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    endpoint: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))  # sha256 of endpoint + canonical body
    status_code: Mapped[int] = mapped_column(Integer)
    response: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[dt.datetime] = mapped_column(TS)


class IntegrationLog(Base):
    """Sanitized external requests/responses: the sandbox evidence for the submission."""

    __tablename__ = "integration_log"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True, init=False)
    at: Mapped[dt.datetime] = mapped_column(TS, index=True)
    direction: Mapped[str] = mapped_column(String(8))  # out | in
    service: Mapped[str] = mapped_column(String(32))  # alpaca | plaid | simulated:*
    endpoint: Mapped[str] = mapped_column(String(255))
    status: Mapped[int | None] = mapped_column(Integer, default=None)
    body: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)


# ---- simulated custodian (Alpaca stand-in; kept later for simulated dividends) --------


class SimPending(Base):
    __tablename__ = "sim_broker_pending"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # transfer | order
    broker_account_id: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column(CASH)
    due_at: Mapped[dt.datetime] = mapped_column(TS)
    symbol: Mapped[str | None] = mapped_column(String(16), default=None)


class SimActivity(Base):
    __tablename__ = "sim_broker_activities"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    broker_account_id: Mapped[str] = mapped_column(String(64), index=True)
    type: Mapped[str] = mapped_column(String(8))  # CSD | FILL | DIV
    occurred_at: Mapped[dt.datetime] = mapped_column(TS)  # when it happened at the custodian
    visible_at: Mapped[dt.datetime] = mapped_column(TS)  # when it shows in the feed (late reports!)
    net_amount: Mapped[Decimal] = mapped_column(CASH)  # effect on custodian cash
    symbol: Mapped[str | None] = mapped_column(String(16), default=None)
    qty: Mapped[Decimal | None] = mapped_column(QTY, default=None)
    price: Mapped[Decimal | None] = mapped_column(PRICE, default=None)
    ref_id: Mapped[str | None] = mapped_column(String(32), default=None)  # transfer or order id
    ex_date: Mapped[dt.date | None] = mapped_column(Date, default=None)
    pay_date: Mapped[dt.date | None] = mapped_column(Date, default=None)
    per_share: Mapped[Decimal | None] = mapped_column(PRICE, default=None)
