from typing import Annotated

from fastapi import APIRouter, Header
from fastapi.responses import JSONResponse

from backend import services
from backend.api.presenters import statement_out, transactions_out
from backend.api.schemas import (
    AmountIn,
    BankLinkOut,
    HoldingOut,
    LatestReturnOut,
    ModelIn,
    ModelOut,
    ModelWeightOut,
    OrderOut,
    PortfolioOut,
    StatementOut,
    TransactionOut,
    TransferOut,
)
from backend.auth import CustomerUser, own_account
from backend.clock import business_date
from backend.domain import ledger, orders, returns
from backend.domain.valuation import price_on, value_account
from backend.idempotency import require_key, run_once
from backend.money import ZERO, parse_amount
from backend.runtime import get_custodians, now, plaid_client
from backend.store import DB

router = APIRouter(prefix="/api", tags=["customer"])


@router.get("/portfolio", response_model=PortfolioOut)
def get_portfolio(user: CustomerUser) -> PortfolioOut:
    with DB.tx() as s:
        t = now()
        c = get_custodians(s)
        services.sync(s, c, t)
        account = own_account(s, user)
        live = c.live(account)
        today = business_date(t)
        v = value_account(s, account.id, today)
        contributions = ledger.contributions(s, account.id, today)
        held = {h.symbol: h for h in v.holdings}

        model = orders.model(account.model_id)
        holdings = []
        for symbol, weight in model.weights:
            price = price_on(s, symbol, today)
            h = held.get(symbol)
            holdings.append(
                HoldingOut(
                    symbol=symbol,
                    target_weight=weight,
                    quantity=h.quantity if h else ZERO,
                    price=price.close,
                    price_date=price.date,
                    market_value=h.value if h else ZERO,
                )
            )

        latest = None
        periods = returns.frozen_periods(s, account.id)
        if periods:
            vs = returns.versions(s, account.id, periods[-1])
            latest = LatestReturnOut(
                period=periods[-1],
                label=returns.period_label(periods[-1]),
                value=vs[-1].return_ratio,
                version=vs[-1].version,
                revised=len(vs) > 1,
            )

        pending = [t_ for t_ in s.transfers.values() if t_.account_id == account.id and t_.status == "pending"]
        available = orders.available_cash(s, account.id, today)
        # Live orders must pass both checks (ledger and Alpaca), so the investable amount is the smaller.
        live_available = min(available, services.live_available_cash(s, live, account)) if live else None
        return PortfolioOut(
            as_of=today,
            account_value=v.total,
            contributions=contributions,
            investment_gain=v.total - contributions,
            cash=v.cash,
            reserved_cash=orders.reserved_cash(s, account.id),
            available_cash=available,
            accrued_dividends=v.accrued_total,
            market_value=v.market_value,
            pending_deposits=[TransferOut.model_validate(p) for p in pending],
            model=model_out(model),
            holdings=holdings,
            bank=BankLinkOut.model_validate(account.bank),  # declared fields only: tokens never leave
            funding_mode="live" if live else "simulated",
            live_available_cash=live_available,
            latest_return=latest,
        )


def model_out(m: orders.Model) -> ModelOut:
    weights = [ModelWeightOut(symbol=sym, weight=w) for sym, w in m.weights]
    return ModelOut(id=m.id, name=m.name, description=m.description, weights=weights)


@router.get("/models", response_model=list[ModelOut])
def list_models(_: CustomerUser) -> list[ModelOut]:
    """The model portfolios a customer can choose, from most conservative to most aggressive."""
    return [model_out(m) for m in orders.MODELS.values()]


@router.post("/portfolio/model", response_model=ModelOut)
def choose_model(body: ModelIn, user: CustomerUser) -> ModelOut:
    """Switch the model new investments follow. Moves no money (so no idempotency key) and
    doesn't rebalance what's already held; open orders keep the split they were placed with."""
    with DB.tx() as s:
        account = own_account(s, user)
        s.lock_account(account.id)  # an invest running now keeps the model it started with
        account.model_id = orders.model(body.model_id).id
        return model_out(orders.MODELS[account.model_id])


@router.get("/orders", response_model=list[OrderOut])
def get_orders(user: CustomerUser) -> list[OrderOut]:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        account = own_account(s, user)
        mine = [o for o in s.orders.values() if o.account_id == account.id]
        return [OrderOut.model_validate(o) for o in sorted(mine, key=lambda o: (o.submitted_at, o.id), reverse=True)]


@router.get("/transactions", response_model=list[TransactionOut])
def get_transactions(user: CustomerUser) -> list[TransactionOut]:
    with DB.tx() as s:
        services.sync(s, get_custodians(s), now())
        return transactions_out(s, own_account(s, user))


@router.get("/statements", response_model=list[StatementOut])
def get_statements(user: CustomerUser) -> list[StatementOut]:
    """Read-only: the page reports what the customer saw with POST /api/statements/seen."""
    with DB.tx() as s:
        account = own_account(s, user)
        return [
            statement_out(s, period, returns.versions(s, account.id, period))
            for period in reversed(returns.frozen_periods(s, account.id))
        ]


@router.post("/statements/seen", status_code=204)
def mark_statements_seen(user: CustomerUser) -> None:
    """The customer's statements page is showing every version: stamp the ones not seen before.
    Only the first view is kept, so repeating this changes nothing."""
    with DB.tx() as s:
        t = now()
        account = own_account(s, user)
        for period in returns.frozen_periods(s, account.id):
            for v in returns.versions(s, account.id, period):
                if v.first_viewed_at is None:
                    v.first_viewed_at = t


IdempotencyHeader = Annotated[str | None, Header(alias="Idempotency-Key")]


@router.post("/deposits", response_model=TransferOut, status_code=201)
def create_deposit(body: AmountIn, user: CustomerUser, idempotency_key: IdempotencyHeader = None) -> JSONResponse:
    """Money movement: requires an Idempotency-Key; a retry with the same key replays the response."""
    key = require_key(idempotency_key)
    amount = parse_amount(body.amount)
    try:
        with DB.tx() as s:
            account = own_account(s, user)
            s.lock_account(account.id)  # before the key lookup, so concurrent duplicates serialize

            def deposit() -> TransferOut:
                transfer = services.deposit(s, get_custodians(s), account, amount, now(), plaid_client())
                return TransferOut.model_validate(transfer)

            return run_once(
                s, user_id=user.id, key=key, endpoint="POST /api/deposits", body=body.model_dump(),
                operation=deposit, status_code=201,
            )  # fmt: skip
    except services.BankConnectionLost as lost:
        # The deposit rolled back; record what Plaid told us in a fresh transaction, then refuse.
        with DB.tx() as s:
            services.record_connection(s, lost)
        raise


@router.post("/invest", response_model=list[OrderOut], status_code=201)
def create_investment(body: AmountIn, user: CustomerUser, idempotency_key: IdempotencyHeader = None) -> JSONResponse:
    """Money movement: requires an Idempotency-Key, which also becomes the custodian's client order id."""
    key = require_key(idempotency_key)
    amount = parse_amount(body.amount)
    with DB.tx() as s:
        account = own_account(s, user)
        s.lock_account(account.id)

        def invest() -> list[OrderOut]:
            t = now()
            c = get_custodians(s)
            services.sync(s, c, t, fresh=True)  # settle anything pending before checking cash
            return [OrderOut.model_validate(o) for o in services.invest(s, c, account, amount, t, key)]

        return run_once(
            s, user_id=user.id, key=key, endpoint="POST /api/invest", body=body.model_dump(),
            operation=invest, status_code=201,
        )  # fmt: skip
