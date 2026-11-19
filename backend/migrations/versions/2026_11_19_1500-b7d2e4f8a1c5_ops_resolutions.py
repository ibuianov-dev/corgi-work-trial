"""ops resolutions: dismissed events, corrections without an event (journal reversals)

Revision ID: b7d2e4f8a1c5
Revises: a4e1b9c2d7f3
Create Date: 2026-11-19 15:00:00.000000

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d2e4f8a1c5"
down_revision: str | Sequence[str] | None = "a4e1b9c2d7f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_events_status", "external_events", type_="check")
    op.create_check_constraint(
        "ck_events_status", "external_events", "status in ('received', 'processed', 'pending_review', 'dismissed')"
    )
    op.alter_column("corrections", "event_id", nullable=True)


def downgrade() -> None:
    op.execute("DELETE FROM corrections WHERE event_id IS NULL")
    op.alter_column("corrections", "event_id", nullable=False)
    op.execute("UPDATE external_events SET status = 'processed' WHERE status = 'dismissed'")
    op.drop_constraint("ck_events_status", "external_events", type_="check")
    op.create_check_constraint(
        "ck_events_status", "external_events", "status in ('received', 'processed', 'pending_review')"
    )
