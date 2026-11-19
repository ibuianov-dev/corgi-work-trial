"""FastAPI app. Run: uv run fastapi dev src/backend/main.py"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend.api import auth_routes, customer, dev, ops
from backend.config import get_settings
from backend.errors import install_error_handlers
from backend.runtime import reset


@asynccontextmanager
async def lifespan(_: FastAPI):
    reset()  # in-memory store: seed on startup
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Corgi Invest API", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    install_error_handlers(app)

    @app.get("/api/health", tags=["meta"])
    def health() -> dict[str, str]:
        return {"status": "ok", "storage": "in-memory", "custodian": "simulated"}

    app.include_router(auth_routes.router)
    app.include_router(customer.router)
    app.include_router(ops.router)
    if settings.enable_dev_routes:
        app.include_router(dev.router)
    return app


app = create_app()
