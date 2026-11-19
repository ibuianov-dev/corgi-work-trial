"""Vercel deploys don't run migrations, so the app has to notice a database that's behind the code."""

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text

from backend.store import DB, SCHEMA_REVISION
from tests.conftest import BACKEND, login


def test_schema_revision_is_the_newest_migration():
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "migrations"))
    assert SCHEMA_REVISION == ScriptDirectory.from_config(cfg).get_current_head(), (
        "A migration was added: set SCHEMA_REVISION in store.py to its revision."
    )


def test_health_reports_a_current_database(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["status"] == "ok" and SCHEMA_REVISION in r.json()["schema"]


def test_an_unmigrated_database_is_reported_instead_of_crashing(client):
    """What production looked like when the code shipped before `alembic upgrade head`."""
    login(client, "customer")
    with DB.tx() as s:
        s.session.execute(text("ALTER TABLE accounts DROP COLUMN live_since"))
        s.session.execute(text("UPDATE alembic_version SET version_num = 'b7d2e4f8a1c5'"))
    try:
        health = client.get("/api/health")
        assert health.status_code == 503 and health.json()["status"] == "database_behind"
        assert "alembic upgrade head" in health.json()["schema"]

        page = client.get("/api/portfolio")  # selects accounts.live_since, which isn't there
        assert page.status_code == 503 and page.json()["error"]["code"] == "database_behind"
    finally:
        with DB.tx() as s:
            s.session.execute(text("ALTER TABLE accounts ADD COLUMN live_since TIMESTAMP WITH TIME ZONE"))
            s.session.execute(text("UPDATE alembic_version SET version_num = :v"), {"v": SCHEMA_REVISION})
