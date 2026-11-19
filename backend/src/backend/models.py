"""Domain records. In-memory for now; each class maps 1:1 to a future Postgres table."""

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal

Role = Literal["customer", "ops"]
TransferStatus = Literal["pending", "settled"]
OrderStatus = Literal["new", "accepted", "partially_filled", "filled", "canceled", "rejected"]
OPEN_ORDER_STATUSES: tuple[OrderStatus, ...] = ("new", "accepted", "partially_filled")
EventStatus = Literal["received", "processed", "pending_review"]
OriginType = Literal["external_event", "order_fill", "correction"]


@dataclass
class User:
    id: str
    email: str
    name: str
    role: Role
    password_hash: str


@dataclass
class BankLink:
    institution: str
    account_name: str
    mask: str
    source: str


@dataclass
class Account:
    id: str
    user_id: str
    broker_account_id: str
    status: str
    bank: BankLink


@dataclass
class Price:
    symbol: str
    date: date
    close: Decimal
    source: str


@dataclass
class Transfer:
    id: str
    account_id: str
    external_id: str  # custodian transfer id
    amount: Decimal
    status: TransferStatus
    initiated_at: datetime
    available_from: date
    source: str
    settled_at: datetime | None = None


@dataclass
class Order:
    id: str
    account_id: str
    client_order_id: str  # our id, sent to the custodian for idempotency
    symbol: str
    notional: Decimal
    status: OrderStatus
    submitted_at: datetime
    source: str
    broker_order_id: str | None = None
    filled_qty: Decimal | None = None
    filled_avg_price: Decimal | None = None
    filled_at: datetime | None = None
    journal_id: str | None = None


@dataclass
class Entry:
    account: str  # ledger account, e.g. customer_cash
    unit: str  # "USD" or a ticker
    amount: Decimal  # debit +, credit -


@dataclass
class Journal:
    id: str
    account_id: str
    kind: str
    effective_date: date  # business date
    posted_at: datetime  # when we recorded it
    origin_type: OriginType
    origin_id: str
    created_by: str
    memo: str  # human-readable description shown in history
    entries: list[Entry]
    reason: str | None = None
    reverses_journal_id: str | None = None
    external_ref: str | None = None  # custodian activity id this journal accounts for
    meta: dict[str, str] = field(default_factory=dict)


@dataclass
class ExternalEvent:
    id: str
    account_id: str
    source: str
    external_id: str
    type: str
    summary: str
    payload: dict[str, str]
    occurred_at: datetime
    received_at: datetime
    status: EventStatus = "received"
    deliveries: int = 1
    journal_ids: list[str] = field(default_factory=list)


@dataclass
class StatementVersion:
    id: str
    account_id: str
    period: str  # "2026-10"
    version: int
    return_ratio: Decimal | None
    inputs: dict[str, Any]  # frozen snapshot of every input; this is what preserves v1
    computed_at: datetime
    first_viewed_at: datetime | None = None
    supersedes_id: str | None = None
    correction_id: str | None = None


@dataclass
class Correction:
    id: str
    account_id: str
    type: str
    event_id: str
    created_by: str
    created_at: datetime
    reason: str
    journal_ids: list[str] = field(default_factory=list)
    statement_changes: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class NormalizedEvent:
    """An external payload mapped to our own event shape at the integration boundary."""

    account_id: str
    source: str
    external_id: str
    type: str
    occurred_at: datetime
    summary: str
    payload: dict[str, str]
