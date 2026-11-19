from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/.env, wherever the process is started from (src/backend/config.py → backend/).
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
DEV_SECRET = "dev-only-insecure-secret-change-me-in-prod"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    env: Literal["dev", "prod"] = "dev"
    database_url: str = ""  # transaction pooler (app)
    database_url_direct: str = ""  # session pooler / direct (migrations)
    jwt_secret: str = DEV_SECRET
    jwt_ttl_minutes: int = 480
    cookie_name: str = "corgi_session"
    cookie_secure: bool = False  # True in production (HTTPS)

    # Alpaca Broker API (sandbox only). Live custody is on when key, secret and account id are set;
    # otherwise everything runs on the simulated custodian (tests, offline dev).
    alpaca_api_key: str = ""
    alpaca_api_secret: str = ""
    alpaca_base_url: str = "https://broker-api.sandbox.alpaca.markets"
    alpaca_account_id: str = ""  # the demo customer's Alpaca account (created by alpaca_setup)
    alpaca_firm_account_id: str = ""  # Broker dashboard firm account; demo reset journals leftover cash here

    # Plaid (sandbox only): bank linking + balance check before each deposit. FUNDING_MODE picks
    # how the linked bank funds Alpaca: a Plaid processor token, or Alpaca's own test bank.
    plaid_client_id: str = ""
    plaid_secret: str = ""
    plaid_env: Literal["sandbox"] = "sandbox"
    plaid_webhook_url: str = ""  # public URL of /api/webhooks/plaid; empty = no webhooks (local dev)
    funding_mode: Literal["plaid_processor", "alpaca_direct"] = "plaid_processor"

    # Simulated custodian: seeded history, dividends, and everything when Alpaca is off.
    enable_dev_routes: bool = True
    sim_settle_seconds: int = 30  # how long a new deposit takes to settle at the fake custodian
    sim_fill_seconds: int = 3  # how long a new order takes to fill

    @property
    def alpaca_enabled(self) -> bool:
        return bool(self.alpaca_api_key and self.alpaca_api_secret and self.alpaca_account_id)

    @property
    def plaid_enabled(self) -> bool:
        return bool(self.plaid_client_id and self.plaid_secret)

    @model_validator(mode="after")
    def _sandbox_only(self) -> Self:
        if "sandbox" not in self.alpaca_base_url:
            raise ValueError("ALPACA_BASE_URL must be the Broker API sandbox; production is never allowed")
        return self

    @model_validator(mode="after")
    def _prod_needs_real_secret(self) -> Self:
        if self.env == "prod" and self.jwt_secret == DEV_SECRET:
            raise ValueError("JWT_SECRET must be set in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
