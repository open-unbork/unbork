"""Hold a schedule a run gate deferred.

Revision ID: 0066_schedule_gate_hold
Revises: 0065_host_protected

Additive (C-066). When an extension's run gate defers a schedule's fire,
the schedule stays due but is not asked again until this time.
"""

import sqlalchemy as sa

from alembic import op

revision = "0066_schedule_gate_hold"
down_revision = "0065_host_protected"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scheduled_actions",
        sa.Column("gate_retry_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("scheduled_actions", "gate_retry_at")
