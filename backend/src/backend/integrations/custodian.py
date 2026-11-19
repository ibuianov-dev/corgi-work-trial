"""Which custodian handles what.

- Alpaca (live sandbox): the demo customer's account. New deposits, orders and their
  status updates, plus cash/positions/transactions for reconciliation.
- Simulated custodian: the seeded history (October, which the sandbox can't backdate),
  dividends (the sandbox can't produce them), and everything when Alpaca isn't configured.
"""

from dataclasses import dataclass

from backend.integrations.alpaca import AlpacaClient
from backend.integrations.fake_broker import FakeBroker
from backend.models import Account


@dataclass
class Custodians:
    sim: FakeBroker
    alpaca: AlpacaClient | None = None
    live_account_id: str | None = None

    def live(self, account: Account) -> AlpacaClient | None:
        """The Alpaca client if this account is held live at Alpaca, else None (simulated)."""
        if self.alpaca is not None and account.broker_account_id == self.live_account_id:
            return self.alpaca
        return None
