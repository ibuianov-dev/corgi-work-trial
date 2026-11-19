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

    def at_alpaca(self, account: Account) -> AlpacaClient | None:
        """The Alpaca client if this account exists at Alpaca. Used for polling, reconciliation
        and bank linking, whatever funding mode the customer picked."""
        if self.alpaca is not None and account.broker_account_id == self.live_account_id:
            return self.alpaca
        return None

    def live(self, account: Account) -> AlpacaClient | None:
        """Where NEW deposits and orders go: Alpaca only when the customer chose live funding
        (a Plaid-linked bank); otherwise the simulated custodian."""
        bank = account.bank
        if bank is None or bank.funding == "simulated":
            return None
        return self.at_alpaca(account)
