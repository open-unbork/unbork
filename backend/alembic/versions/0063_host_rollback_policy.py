"""Rollback policy on hosts, and what became of a host run's snapshot.

Revision ID: 0063_host_rollback_policy
Revises: 0062_rename_labdog_names

Additive (C-004). ``hosts.stateful`` marks a host that holds data a
rollback would lose; ``hosts.rollback_mode`` is ``auto``, ``confirm`` or
``never``, NULL for the default (``confirm`` when stateful, else
``auto``). ``action_host_runs.rollback_state`` records what happened to a
failed run's snapshot, and ``unquiesce_owed`` that a quiesced host was
left closed while its rollback waits for confirmation (D-54).
"""

import sqlalchemy as sa

from alembic import op

revision = "0063_host_rollback_policy"
down_revision = "0062_rename_labdog_names"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "hosts",
        sa.Column("stateful", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("hosts", sa.Column("rollback_mode", sa.String(10), nullable=True))
    op.add_column("action_host_runs", sa.Column("rollback_state", sa.String(24), nullable=True))
    op.add_column(
        "action_host_runs",
        sa.Column("unquiesce_owed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("action_host_runs", "unquiesce_owed")
    op.drop_column("action_host_runs", "rollback_state")
    op.drop_column("hosts", "rollback_mode")
    op.drop_column("hosts", "stateful")
