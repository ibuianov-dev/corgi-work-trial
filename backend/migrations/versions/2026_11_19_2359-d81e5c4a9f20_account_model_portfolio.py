"""accounts.model_id: the model portfolio a customer's new investments follow

Revision ID: d81e5c4a9f20
Revises: c3f9a7e2b6d4
Create Date: 2026-11-19 23:59:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d81e5c4a9f20"
down_revision: str | Sequence[str] | None = "c3f9a7e2b6d4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing accounts keep the one model there used to be (60/30/10).
    op.add_column("accounts", sa.Column("model_id", sa.String(32), nullable=False, server_default="balanced"))


def downgrade() -> None:
    op.drop_column("accounts", "model_id")
