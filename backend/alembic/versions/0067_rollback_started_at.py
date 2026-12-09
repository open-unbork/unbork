"""When a confirmed rollback started, and an index for held rollbacks.

Revision ID: 0067_rollback_started_at
Revises: 0066_schedule_gate_hold

Additive (stage 4 review). ``rollback_started_at`` lets the action
sweeper end a confirmed rollback whose worker died: until then the host
stayed ``rolling_back``, which ``check_host_busy`` reads as busy, for
good. The partial index serves that check, which runs on every claim and
drift tick, without visiting every historical host run of the host.
"""

import sqlalchemy as sa

from alembic import op

revision = "0067_rollback_started_at"
down_revision = "0066_schedule_gate_hold"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "action_host_runs",
        sa.Column("rollback_started_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_action_host_runs_rollback_held",
        "action_host_runs",
        ["host_id"],
        postgresql_where=sa.text("rollback_state IN ('awaiting_confirmation', 'rolling_back')"),
    )


def downgrade() -> None:
    op.drop_index("ix_action_host_runs_rollback_held", table_name="action_host_runs")
    op.drop_column("action_host_runs", "rollback_started_at")
