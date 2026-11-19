"""alpaca poll time and reset cutoff: sync_cursors.alpaca_polled_at (poll Alpaca at most once per
interval per account), accounts.live_since (reconciliation ignores Alpaca activity from before a reset)

Revision ID: c3f9a7e2b6d4
Revises: b7d2e4f8a1c5
Create Date: 2026-11-19 23:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c3f9a7e2b6d4"
down_revision: str | Sequence[str] | None = "b7d2e4f8a1c5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("sync_cursors", sa.Column("alpaca_polled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("accounts", sa.Column("live_since", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("accounts", "live_since")
    op.drop_column("sync_cursors", "alpaca_polled_at")
