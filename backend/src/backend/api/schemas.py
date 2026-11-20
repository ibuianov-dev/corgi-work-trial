"""Request/response bodies. Mirrors frontend/src/api/types.ts. Decimals go out as plain strings."""

import datetime as dt
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer

from backend.money import fmt

Dec = Annotated[Decimal, PlainSerializer(fmt, return_type=str, when_used="json")]


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


# ---- requests -----------------------------------------------------------------------


class LoginIn(Schema):
    email: str
    password: str


class AmountIn(Schema):
    amount: str = Field(description='USD amount as a string, e.g. "250.00"')


class ModelIn(Schema):
    model_id: str


class ReasonIn(Schema):
    reason: str


class ResolveIn(Schema):
    action: Literal["apply", "accept_custodian", "dismiss"]
    reason: str


class DividendReportIn(Schema):
    symbol: str
    ex_date: date
    pay_date: date
    rate_per_share: str


# ---- responses ----------------------------------------------------------------------


class UserOut(Schema):
    id: str
    email: str
    name: str
    role: Literal["customer", "ops"]


class BankLinkOut(Schema):
    institution: str
    account_name: str
    mask: str
    source: str
    funding: str = "simulated"  # plaid_processor(_pending) | alpaca_test_bank | simulated
    connection: Literal["ok", "needs_reconnect", "revoked"] = "ok"  # from Plaid webhooks
    connection_error: str | None = None  # Plaid's error code, e.g. ITEM_LOGIN_REQUIRED
    disconnect_at: datetime | None = None  # Plaid warned the connection ends then


class LinkTokenIn(Schema):
    update: bool = False  # Link update mode: repair the current bank link instead of adding one


class LinkTokenOut(Schema):
    link_token: str
    expiration: datetime


PlaidSandboxWebhook = Literal[
    "ITEM_LOGIN_REQUIRED", "LOGIN_REPAIRED", "USER_PERMISSION_REVOKED", "PENDING_DISCONNECT", "NEW_ACCOUNTS_AVAILABLE"
]


class FirePlaidWebhookIn(Schema):
    code: PlaidSandboxWebhook


class PlaidExchangeIn(Schema):
    public_token: str
    account_id: str | None = None  # from Link's metadata; defaults to the item's first checking account


class TransferOut(Schema):
    id: str
    external_id: str | None
    amount: Dec
    status: Literal["pending", "settled", "failed"]
    initiated_at: datetime
    settled_at: datetime | None
    available_from: date
    source: str


class HoldingOut(Schema):
    symbol: str
    target_weight: Dec
    quantity: Dec
    price: Dec
    price_date: date
    market_value: Dec


class ModelWeightOut(Schema):
    symbol: str
    weight: Dec


class ModelOut(Schema):
    id: str
    name: str
    description: str
    weights: list[ModelWeightOut]


class LatestReturnOut(Schema):
    period: str
    label: str
    value: Dec | None
    version: int
    revised: bool


class PortfolioOut(Schema):
    as_of: date
    account_value: Dec
    contributions: Dec
    investment_gain: Dec
    cash: Dec
    reserved_cash: Dec
    available_cash: Dec
    accrued_dividends: Dec
    market_value: Dec
    pending_deposits: list[TransferOut]
    model: ModelOut  # the model new investments follow
    holdings: list[HoldingOut]
    bank: BankLinkOut
    funding_mode: Literal["simulated", "live"]  # where new deposits and orders go
    live_available_cash: Dec | None = None  # min(ledger available, Alpaca cash − open live orders); live mode only
    latest_return: LatestReturnOut | None


class OrderOut(Schema):
    id: str
    client_order_id: str
    alpaca_order_id: str | None = Field(validation_alias="broker_order_id")
    symbol: str
    notional: Dec
    status: str
    filled_qty: Dec | None
    filled_avg_price: Dec | None
    submitted_at: datetime
    filled_at: datetime | None
    journal_id: str | None
    source: str


TransactionKind = Literal["deposit", "buy", "dividend_earned", "dividend_paid", "correction"]


class TransactionOut(Schema):
    id: str
    date: dt.date
    kind: TransactionKind
    description: str
    amount: Dec
    status: str
    available_from: dt.date | None = None  # dt.date: the field above is named `date`
    journal_id: str | None
    source: str


class FlowOut(Schema):
    date: date
    amount: Dec
    weight: str
    weight_ratio: Dec
    weighted: Dec
    journal_id: str


class SnapshotHoldingOut(Schema):
    symbol: str
    quantity: Dec
    price: Dec
    value: Dec


class SnapshotDividendOut(Schema):
    symbol: str
    ex_date: date
    pay_date: date
    amount: Dec
    journal_id: str


class StatementInputsOut(Schema):
    days_in_month: int
    bmv: Dec
    bmv_date: date
    emv_date: date
    cash: Dec
    holdings: list[SnapshotHoldingOut]
    market_value: Dec
    dividends: list[SnapshotDividendOut]
    accrued_dividends: Dec
    emv: Dec
    flows: list[FlowOut]
    net_flows: Dec
    denominator: Dec
    gain: Dec
    journal_ids: list[str]


class CorrectionRefOut(Schema):
    id: str
    type: str  # late_dividend | dividend_custodian_amount | accepted_deposit(_amount) | reversal
    event_id: str | None  # None for a journal reversal started from the ledger
    event_source: str | None  # where that event came from (alpaca, simulated:alpaca, ...)
    created_by: str
    created_at: datetime
    reason: str


class StatementVersionOut(Schema):
    id: str
    version: int
    return_: Dec | None = Field(serialization_alias="return")
    computed_at: datetime
    first_viewed_at: datetime | None
    supersedes_id: str | None
    correction: CorrectionRefOut | None
    inputs: StatementInputsOut


class StatementOut(Schema):
    period: str
    label: str
    versions: list[StatementVersionOut]


class EventOut(Schema):
    id: str
    source: str
    external_id: str
    type: str
    summary: str
    occurred_at: datetime
    received_at: datetime
    status: str
    deliveries: int
    journal_ids: list[str]
    payload: dict[str, str]
    actions: list[str] = []  # what ops can do while it waits for review
    review_note: str | None = None  # why it's waiting, in plain words


class StatementChangeOut(Schema):
    period: str
    from_id: str
    to_id: str
    from_return: Dec | None
    to_return: Dec | None


class CorrectionOut(Schema):
    id: str
    type: str
    event_id: str | None  # None for a journal reversal started from the ledger
    created_by: str
    created_at: datetime
    reason: str
    journal_ids: list[str]
    statement_changes: list[StatementChangeOut]


class ReconItemOut(Schema):
    key: str
    label: str
    kind: Literal["money", "qty"]
    ledger: Dec | None
    custodian: Dec | None
    difference: Dec
    status: str
    note: str | None = None
    event_id: str | None = None  # the event waiting for review that explains this line
    importable: bool = False  # custodian activity we never received: ops can pull it in for review


class ReconciliationOut(Schema):
    as_of: datetime
    items: list[ReconItemOut]


class EntryOut(Schema):
    account: str
    unit: str
    amount: Dec


class JournalOut(Schema):
    id: str
    kind: str
    effective_date: date
    posted_at: datetime
    origin_type: str
    origin_id: str
    created_by: str
    reason: str | None
    reverses_journal_id: str | None
    reversed_by: str | None = None
    reversible: bool = False
    zero_sum: bool
    entries: list[EntryOut]


class LedgerOut(Schema):
    balances: list[EntryOut]
    journals: list[JournalOut]


class IntegrationLogOut(Schema):
    id: int
    at: datetime
    direction: str
    service: str
    endpoint: str
    status: int | None
    body: dict | None
