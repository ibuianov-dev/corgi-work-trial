"""transfers can fail

Revision ID: cffaa95b9ba5
Revises: 76342074326c
Create Date: 2026-11-18 18:40:32.014146

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "cffaa95b9ba5"
down_revision: str | Sequence[str] | None = "76342074326c"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """A live ACH transfer can be canceled, rejected or returned."""
    op.drop_constraint("ck_transfers_status", "transfers", type_="check")
    op.create_check_constraint("ck_transfers_status", "transfers", "status in ('pending', 'settled', 'failed')")


def downgrade() -> None:
    op.drop_constraint("ck_transfers_status", "transfers", type_="check")
    op.create_check_constraint("ck_transfers_status", "transfers", "status in ('pending', 'settled')")
