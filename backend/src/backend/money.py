"""The only module that rounds. Everything else does exact Decimal math."""

import re
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from backend.errors import ApiError

CENT = Decimal("0.01")
QTY_STEP = Decimal("0.000000001")  # 9 dp, Alpaca fractional-share precision
RATIO_STEP = Decimal("0.00000001")  # returns stored as NUMERIC(12,8)
ZERO = Decimal("0")
ZERO_CASH = Decimal("0.00")  # start value for USD sums, so an empty sum still reads "0.00"

_MONEY_RE = re.compile(r"^\d{1,12}(\.\d{1,2})?$")


def D(value: str | int | Decimal) -> Decimal:
    """Build a Decimal. Floats are rejected on purpose."""
    if isinstance(value, float):
        raise TypeError("never build money from a float")
    return value if isinstance(value, Decimal) else Decimal(value)


def round_cash(x: Decimal) -> Decimal:
    """Half-up to the cent. Only used when an amount is about to be posted as cash."""
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def round_qty(x: Decimal) -> Decimal:
    return x.quantize(QTY_STEP, rounding=ROUND_HALF_UP)


def round_ratio(x: Decimal) -> Decimal:
    return x.quantize(RATIO_STEP, rounding=ROUND_HALF_UP)


def parse_amount(raw: str) -> Decimal:
    """Parse a user-entered USD amount like "250" or "250.00". Must be positive."""
    raw = raw.strip()
    if not _MONEY_RE.match(raw):
        raise ApiError(422, "invalid_amount", "Enter an amount like 250.00.")
    amount = round_cash(Decimal(raw))  # exact: at most 2 dp already
    if amount <= ZERO:
        raise ApiError(422, "invalid_amount", "Amount must be greater than zero.")
    return amount


def fmt(x: Decimal) -> str:
    """Plain decimal string, never scientific notation."""
    return format(x, "f")


def jsonable(value: Any) -> Any:
    """Decimals → plain strings (recursively) so snapshots survive JSONB exactly."""
    if isinstance(value, Decimal):
        return fmt(value)
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [jsonable(v) for v in value]
    return value
