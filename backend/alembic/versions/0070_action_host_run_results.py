"""Structured per-host results of an action run.

Revision ID: 0070_action_host_run_results
Revises: 0069_action_run_rerun

Additive (S-013). ``action_host_runs.results`` holds what the pack's
playbook set with ``set_stats``; NULL when it set nothing.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0070_action_host_run_results"
down_revision = "0069_action_run_rerun"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("action_host_runs", sa.Column("results", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("action_host_runs", "results")
