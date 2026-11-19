"""Reproducible demo data, built by replaying the story through the real code paths.

  Oct 2   $10,000 deposit initiated → settles Oct 5
  Oct 6   invest $10,000 → VTI 60% / BND 30% / VXUS 10%, filled
  Oct 20  $2,000 deposit initiated → settles Oct 22 (custodian delivers it twice; applied once)
  Oct 23  invest $2,000, filled → fully invested: the demo starts with $0 cash, so any money
          added from here on is live (Alpaca), not simulated
  Nov 1   October statement v1 frozen; the customer views it Nov 3
  Nov 17  custodian reports a BND dividend: ex-date Oct 30, paid Nov 5 → waits for ops review

Nothing here writes ledger rows directly: every number comes out of the ledger + returns engine.

  uv run python -m backend.seed      # wipe the database and re-seed
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from argon2 import PasswordHasher

from backend.config import Settings
from backend.domain import funding, returns
from backend.ingestion import ingest, poll_custodian
from backend.integrations.custodian import Custodians
from backend.integrations.fake_broker import FakeBroker, to_event
from backend.models import Account, BankLink, Price, User
from backend.money import D
from backend.services import invest
from backend.store import Store

DEMO_PASSWORD = "demo1234"
PRICE_SOURCE = "simulated:price_table"

# Documented price table (simulated). Valuation uses the latest close on or before a date.
PRICE_TABLE: list[tuple[str, date, str]] = [
    ("VTI", date(2026, 10, 6), "288.00"),
    ("BND", date(2026, 10, 6), "72.50"),
    ("VXUS", date(2026, 10, 6), "63.00"),
    ("VTI", date(2026, 10, 23), "291.20"),
    ("BND", date(2026, 10, 23), "72.90"),
    ("VXUS", date(2026, 10, 23), "62.80"),
    ("VTI", date(2026, 10, 31), "295.80"),
    ("BND", date(2026, 10, 31), "73.40"),
    ("VXUS", date(2026, 10, 31), "63.36"),
    ("VTI", date(2026, 11, 18), "298.00"),
    ("BND", date(2026, 11, 18), "73.50"),
    ("VXUS", date(2026, 11, 18), "64.50"),
]


def at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def price_lookup(symbol: str, d: date) -> Decimal:
    """The simulated market: what the fake custodian fills at."""
    rows = [(day, close) for sym, day, close in PRICE_TABLE if sym == symbol and day <= d]
    if not rows:
        raise ValueError(f"no price for {symbol} on or before {d}")
    return D(max(rows)[1])


def make_broker(s: Store, settings: Settings) -> FakeBroker:
    return FakeBroker(s, price_lookup, settings.sim_settle_seconds, settings.sim_fill_seconds)


def seed(s: Store, settings: Settings) -> None:
    """Populate an empty database."""
    broker = make_broker(s, settings)
    ph = PasswordHasher()

    for sym, day, close in PRICE_TABLE:
        s.add(Price(sym, day, D(close), PRICE_SOURCE))
    s.users["U-1"] = User("U-1", "customer@corgi.demo", "Alex Rivera", "customer", ph.hash(DEMO_PASSWORD))
    s.users["U-2"] = User("U-2", "ops@corgi.demo", "Sam Ortiz", "ops", ph.hash(DEMO_PASSWORD))
    # The customer's custodian account: the real Alpaca sandbox account when configured, so new
    # activity goes live there; the seeded October history stays on the simulated custodian.
    s.accounts["A-1"] = Account("A-1", "U-1", settings.alpaca_account_id or "brk_demo_0001", "active")
    s.add(
        BankLink(
            "BL-1",
            "A-1",
            "First Platypus Bank",
            "Simulated Checking",
            "0000",
            "simulated:plaid",
            at("2026-10-01T12:00:00"),
        )
    )
    account = s.accounts["A-1"]
    s.session.refresh(account)  # load the bank relationship

    def deposit(amount: str, initiated: str, settles: str) -> None:
        resp = broker.create_transfer(account.broker_account_id, D(amount), at(initiated), at(settles))
        funding.record_transfer(
            s,
            account_id=account.id,
            external_id=resp["id"],
            amount=D(amount),
            initiated_at=at(initiated),
            expected_settlement=resp["expected_settlement"],
            source=broker.source,
        )

    def poll(when: str) -> None:
        poll_custodian(s, broker, account, at(when))

    deposit("10000.00", "2026-10-02T14:03:00", "2026-10-05T13:00:00")
    poll("2026-10-05T13:02:11")

    invest(s, Custodians(sim=broker), account, D("10000.00"), at("2026-10-06T14:31:00"))
    poll("2026-10-06T14:31:20")

    deposit("2000.00", "2026-10-20T16:41:00", "2026-10-22T13:00:00")
    poll("2026-10-22T13:01:48")
    # The custodian re-delivers the same settlement: dedupe counts it, balances don't change.
    settled = broker.activities(account.broker_account_id, at("2026-10-22T13:01:48"))[-1]
    ingest(s, to_event(settled, account.id), at("2026-10-22T13:05:00"))

    invest(s, Custodians(sim=broker), account, D("2000.00"), at("2026-10-23T14:30:00"))
    poll("2026-10-23T14:30:20")

    v1 = returns.freeze_month(s, account.id, "2026-10", at("2026-11-01T06:00:00"))
    v1.first_viewed_at = at("2026-11-03T15:12:00")

    broker.report_dividend(
        account.broker_account_id,
        "BND",
        date(2026, 10, 30),
        date(2026, 11, 5),
        D("0.205"),
        reported_at=at("2026-11-17T09:00:00"),
    )
    poll("2026-11-17T09:00:03")


if __name__ == "__main__":
    from backend.runtime import reset

    reset()
    print("Database wiped and re-seeded.")
