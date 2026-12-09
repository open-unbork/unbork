"""What a host run's rollback discarded.

Revision ID: 0064_host_run_rollback_record
Revises: 0063_host_rollback_policy

Additive (C-006). When a host run's VM is rolled back, these say when the
snapshot it went back to was taken, when the rollback ran, and how many
seconds of writes on the host lay between them. NULL for a host run that
was not rolled back.
"""

import sqlalchemy as sa

from alembic import op

revision = "0064_host_run_rollback_record"
down_revision = "0063_host_rollback_policy"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "action_host_runs", sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "action_host_runs",
        sa.Column("snapshot_taken_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "action_host_runs", sa.Column("rollback_discarded_seconds", sa.Integer(), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("action_host_runs", "rollback_discarded_seconds")
    op.drop_column("action_host_runs", "snapshot_taken_at")
    op.drop_column("action_host_runs", "rolled_back_at")
