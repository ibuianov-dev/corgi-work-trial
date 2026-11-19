"""FastAPI app. Run: uv run fastapi dev src/backend/main.py"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.exc import ProgrammingError
from starlette.concurrency import run_in_threadpool

from backend.api import auth_routes, banking, customer, dev, ops, webhooks
from backend.config import get_settings
from backend.errors import install_error_handlers
from backend.runtime import ensure_seeded
from backend.store import DB, SCHEMA_REVISION


def schema_problem() -> str | None:
    """Why the database doesn't match this code, or None. A deploy doesn't run migrations."""
    with DB.tx() as s:
        at = s.schema_revision()
    if at == SCHEMA_REVISION:
        return None
    return (
        f"The database is at migration {at}, but this code needs {SCHEMA_REVISION}. "
        "Run: cd backend && uv run alembic upgrade head"
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    ensure_seeded()  # first boot on an empty database; existing data is never touched
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Corgi Invest API", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    install_error_handlers(app)

    @app.exception_handler(ProgrammingError)
    async def _schema_mismatch(_: Request, exc: ProgrammingError) -> JSONResponse:
        """A missing column or table usually means the database wasn't migrated: say so plainly."""
        if (problem := await run_in_threadpool(schema_problem)) is None:
            raise exc
        return JSONResponse({"error": {"code": "database_behind", "message": problem}}, status_code=503)

    @app.get("/api/health", tags=["meta"])
    def health(response: Response) -> dict[str, str]:
        """What this deployment is wired to (no secrets, no external calls). 503 when the database
        is behind the code, so a missed migration shows up here instead of as errors on every page."""
        st = get_settings()
        problem = schema_problem()
        if problem:
            response.status_code = 503
        return {
            "status": "database_behind" if problem else "ok",
            "storage": "postgres",
            "schema": problem or f"current ({SCHEMA_REVISION})",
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
