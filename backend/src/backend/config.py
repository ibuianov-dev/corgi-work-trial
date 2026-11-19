from functools import lru_cache
from typing import Literal, Self

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-only-insecure-secret-change-me-in-prod"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    env: Literal["dev", "prod"] = "dev"
    database_url: str = ""  # transaction pooler (app)
    database_url_direct: str = ""  # session pooler / direct (migrations)
    jwt_secret: str = DEV_SECRET
    jwt_ttl_minutes: int = 480
    cookie_name: str = "corgi_session"
    cookie_secure: bool = False  # True in production (HTTPS)

    # Simulation controls (no integrations yet: the custodian is a fake in-memory broker).
    enable_dev_routes: bool = True
    sim_settle_seconds: int = 30  # how long a new deposit takes to settle at the fake custodian
    sim_fill_seconds: int = 3  # how long a new order takes to fill

    @model_validator(mode="after")
    def _prod_needs_real_secret(self) -> Self:
        if self.env == "prod" and self.jwt_secret == DEV_SECRET:
            raise ValueError("JWT_SECRET must be set in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
