"""Account value at a date = cash + Σ qty × documented price + accrued dividends."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from backend.domain import ledger
from backend.errors import ApiError
from backend.models import Price
from backend.money import ZERO, ZERO_CASH
from backend.store import Store

DIVIDEND_EX = "dividend_ex_date"
DIVIDEND_PAID = "dividend_paid"


@dataclass
class HoldingValue:
    symbol: str
    quantity: Decimal
    price: Price
    value: Decimal


@dataclass
class AccruedDividend:
    journal_id: str
    symbol: str
    ex_date: str
    pay_date: str
    amount: Decimal


@dataclass
class Valuation:
    as_of: date
    cash: Decimal
    holdings: list[HoldingValue]
    market_value: Decimal
    accrued: list[AccruedDividend]
    accrued_total: Decimal
    total: Decimal


def price_on(s: Store, symbol: str, d: date) -> Price:
    """Latest documented close on or before d."""
    candidates = [p for p in s.prices if p.symbol == symbol and p.date <= d]
    if not candidates:
        raise ApiError(500, "missing_price", f"No documented price for {symbol} on or before {d}.")
    return max(candidates, key=lambda p: p.date)


def accrued_dividends(s: Store, account_id: str, d: date) -> list[AccruedDividend]:
    """Dividends whose ex-date has passed by d but which are not yet paid by d."""
    journals = ledger.journals_for(s, account_id, d)
    paid = {j.meta.get("dividend_key") for j in journals if j.kind == DIVIDEND_PAID}
    out = []
    for j in journals:
        if j.kind != DIVIDEND_EX or j.meta.get("dividend_key") in paid:
            continue
        amount = sum((e.amount for e in j.entries if e.account == ledger.CUSTODIAN_CLEARING), ZERO)
        out.append(AccruedDividend(j.id, j.meta["symbol"], j.meta["ex_date"], j.meta["pay_date"], amount))
    return out


def value_account(s: Store, account_id: str, d: date) -> Valuation:
    cash = ledger.balance(s, account_id, ledger.CUSTOMER_CASH, ledger.USD, d)
    rows = []
    for symbol, qty in sorted(ledger.holdings(s, account_id, d).items()):
        price = price_on(s, symbol, d)
        rows.append(HoldingValue(symbol, qty, price, qty * price.close))
    market_value = sum((h.value for h in rows), ZERO)
    accrued = accrued_dividends(s, account_id, d)
    accrued_total = sum((a.amount for a in accrued), ZERO_CASH)
    return Valuation(d, cash, rows, market_value, accrued, accrued_total, cash + market_value + accrued_total)
