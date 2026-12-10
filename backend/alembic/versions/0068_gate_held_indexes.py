"""Indexes for the run gate retry task's claim.

Revision ID: 0068_gate_held_indexes
Revises: 0067_rollback_started_at

Additive (PR-42, stage 5 review). While an extension's run gate is
installed, ``app.tasks.run_gate_retry`` claims due held rows every minute
with ``ORDER BY gate_retry_at, id ... FOR UPDATE SKIP LOCKED``. Without an
index that scanned ``sync_jobs`` and ``action_runs``, which only grow.
Partial: only held rows carry ``gate_retry_at``.
"""

import sqlalchemy as sa

from alembic import op

revision = "0068_gate_held_indexes"
down_revision = "0067_rollback_started_at"
branch_labels = None
depends_on = None

HELD = sa.text("gate_retry_at IS NOT NULL")


def upgrade() -> None:
    op.create_index(
        "ix_sync_jobs_gate_held", "sync_jobs", ["gate_retry_at", "id"], postgresql_where=HELD
    )
    op.create_index(
        "ix_action_runs_gate_held", "action_runs", ["gate_retry_at", "id"], postgresql_where=HELD
    )


def downgrade() -> None:
    op.drop_index("ix_action_runs_gate_held", table_name="action_runs")
    op.drop_index("ix_sync_jobs_gate_held", table_name="sync_jobs")
