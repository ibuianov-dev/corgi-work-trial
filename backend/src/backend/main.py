"""FastAPI app. Run: uv run fastapi dev src/backend/main.py"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import auth_routes, banking, customer, dev, ops, webhooks
from backend.config import get_settings
from backend.errors import install_error_handlers
from backend.runtime import ensure_seeded


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_seeded()  # first boot on an empty database; existing data is never touched
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Corgi Invest API", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    install_error_handlers(app)

    @app.get("/api/health", tags=["meta"])
    def health() -> dict[str, str]:
        """What this deployment is wired to (no secrets, no external calls)."""
        st = get_settings()
        return {
            "status": "ok",
            "storage": "postgres",
            "custodian": "alpaca sandbox + simulated history" if st.alpaca_enabled else "simulated",
            "bank_data": "plaid sandbox" if st.plaid_enabled else "off",
            "plaid_webhooks": "on" if st.plaid_webhook_url else "off",
        }

    app.include_router(auth_routes.router)
    app.include_router(customer.router)
    app.include_router(banking.router)
    app.include_router(ops.router)
    app.include_router(webhooks.router)  # no cookie: signature-verified
    if settings.enable_dev_routes:
        app.include_router(dev.router)
    return app


app = create_app()
