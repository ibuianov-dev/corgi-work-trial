"""bank connection status (Plaid webhooks)

Revision ID: a4e1b9c2d7f3
Revises: 7cabf2c1269f
Create Date: 2026-11-19 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a4e1b9c2d7f3"
down_revision: str | Sequence[str] | None = "7cabf2c1269f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("bank_links", sa.Column("connection", sa.String(length=16), nullable=False, server_default="ok"))
    op.add_column("bank_links", sa.Column("connection_error", sa.String(length=64), nullable=True))
    op.add_column("bank_links", sa.Column("disconnect_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_bank_links_connection", "bank_links", "connection in ('ok', 'needs_reconnect', 'revoked')"
    )


def downgrade() -> None:
    op.drop_constraint("ck_bank_links_connection", "bank_links", type_="check")
    op.drop_column("bank_links", "disconnect_at")
    op.drop_column("bank_links", "connection_error")
    op.drop_column("bank_links", "connection")
