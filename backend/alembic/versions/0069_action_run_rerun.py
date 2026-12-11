"""Link a rerun to the run it retries, and narrow a run to a host subset.

Revision ID: 0069_action_run_rerun
Revises: 0068_gate_held_indexes

Additive (C-017). ``rerun_of_id`` points at the run a rerun retries;
``SET NULL`` so retention deleting the original keeps the rerun.
``target_host_ids`` narrows a group target to the listed hosts (the failed
ones of the original); NULL means the whole target, as before.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0069_action_run_rerun"
down_revision = "0068_gate_held_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "action_runs",
        sa.Column(
            "rerun_of_id",
            sa.Integer(),
            sa.ForeignKey("action_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_index("ix_action_runs_rerun_of_id", "action_runs", ["rerun_of_id"])
    op.add_column("action_runs", sa.Column("target_host_ids", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("action_runs", "target_host_ids")
    op.drop_index("ix_action_runs_rerun_of_id", table_name="action_runs")
    op.drop_column("action_runs", "rerun_of_id")
