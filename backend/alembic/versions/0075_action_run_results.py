"""A group run's run-level set_stats data, on the run.

PR-48. A group-dispatch run stored the playbook's run-level ``set_stats``
data on every member's ``action_host_runs.results``, so a group of 40 held
40 copies. It is now stored once in ``action_runs.results``, and members
keep only their own ``per_host`` entries. Additive: a nullable column.
Rows written before this keep their copies; nothing is moved.

Revision ID: 0075_action_run_results
Revises: 0074_run_stream_indexes
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0075_action_run_results"
down_revision = "0074_run_stream_indexes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "action_runs", sa.Column("results", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("action_runs", "results")
