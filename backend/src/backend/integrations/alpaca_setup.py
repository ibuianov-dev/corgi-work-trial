"""One-time: open the demo customer's brokerage account in the Alpaca sandbox.

  uv run python -m backend.integrations.alpaca_setup

Creates the account with fictional KYC data, waits until Alpaca approves it, links a test
bank (ACH relationship) and prints the ALPACA_ACCOUNT_ID to put in .env / Vercel. If
ALPACA_ACCOUNT_ID is already set, it only checks that account and its bank link.
All calls are recorded in integration_log (sanitized).
"""

import secrets
import sys
import time
import uuid

from backend.clock import now
from backend.config import get_settings
from backend.integrations.alpaca import TEST_BANK, AlpacaClient
from backend.runtime import record_integration_call


def _sandbox_tax_id() -> str:
    """Random, correctly formatted SSN for the sandbox only (Alpaca rejects 666-xx and
    placeholders like 123-45-6789). Never stored by us and masked in integration_log."""
    rng = secrets.SystemRandom()
    return f"{rng.randint(100, 665):03d}-{rng.randint(10, 99):02d}-{rng.randint(1000, 9999):04d}"


# Fictional customer (matches the seeded "Alex Rivera"); the phone is in the reserved 555-01xx range.
FICTIONAL_CUSTOMER = {
    "contact": {
        "email_address": f"alex.rivera+{uuid.uuid4().hex[:8]}@example.com",  # unique per account
        "phone_number": "555-555-0142",
        "street_address": ["1 Demo Way"],
        "city": "San Mateo",
        "state": "CA",
        "postal_code": "94401",
        "country": "USA",
    },
    "identity": {
        "given_name": "Alex",
        "family_name": "Rivera",
        "date_of_birth": "1990-04-12",
        "tax_id": _sandbox_tax_id(),
        "tax_id_type": "USA_SSN",
        "country_of_citizenship": "USA",
        "country_of_birth": "USA",
        "country_of_tax_residence": "USA",
        "funding_source": ["employment_income"],
    },
    "disclosures": {
        "is_control_person": False,
        "is_affiliated_exchange_or_finra": False,
        "is_politically_exposed": False,
        "immediate_family_exposed": False,
    },
    "enabled_assets": ["us_equity"],
}


CLOSED = {"ACCOUNT_CLOSED", "REJECTED", "DISABLED", "INACTIVE"}


def wait_for(fetch, done, what: str, timeout: float = 120) -> dict:
    deadline = time.monotonic() + timeout
    while True:
        item = fetch()
        if done(item):
            return item
        if time.monotonic() > deadline:
            sys.exit(f"Timed out waiting for {what} (last status: {item.get('status')}).")
        print(f"  waiting for {what}… (status {item.get('status')})")
        time.sleep(5)


def main() -> None:
    st = get_settings()
    if not (st.alpaca_api_key and st.alpaca_api_secret):
        sys.exit("Set ALPACA_API_KEY and ALPACA_API_SECRET in backend/.env first.")
    client = AlpacaClient(st.alpaca_api_key, st.alpaca_api_secret, st.alpaca_base_url, log=record_integration_call)

    account_id = st.alpaca_account_id
    if account_id and client.get_account(account_id).get("status") in CLOSED:
        # "Populate sandbox" / "Reset sandbox" in Alpaca's dashboard closes existing accounts.
        print(f"ALPACA_ACCOUNT_ID {account_id} is closed at Alpaca; opening a new account.")
        account_id = ""
    if account_id:
        print(f"Using existing ALPACA_ACCOUNT_ID {account_id}")
    else:
        signed = now().isoformat()
        agreements = [
            {"agreement": name, "signed_at": signed, "ip_address": "127.0.0.1"}
            for name in ("customer_agreement", "account_agreement")
        ]
        account_id = client.create_account({**FICTIONAL_CUSTOMER, "agreements": agreements})["id"]
        print(f"Created Alpaca sandbox account {account_id}")

    account = wait_for(
        lambda: client.get_account(account_id), lambda a: a.get("status") == "ACTIVE", "account approval"
    )
    print(f"Account status: {account['status']}")

    relationships = client.list_ach_relationships(account_id)
    if not any(r.get("status") in ("APPROVED", "QUEUED", "PENDING") for r in relationships):
        rel = client.create_ach_relationship(account_id, TEST_BANK)
        print(f"Linked test bank (ACH relationship {rel['id']})")
    wait_for(
        lambda: max(client.list_ach_relationships(account_id), key=lambda r: r.get("created_at", "")),
        lambda r: r.get("status") == "APPROVED",
        "bank link approval",
    )
    print("Bank link approved.\n")

    if account_id != st.alpaca_account_id:
        print("Add this to backend/.env and to the Vercel environment variables, then reset the demo data:\n")
        print(f"ALPACA_ACCOUNT_ID={account_id}")


if __name__ == "__main__":
    main()
