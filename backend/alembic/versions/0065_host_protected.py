"""Protected hosts.

Revision ID: 0065_host_protected
Revises: 0064_host_run_rollback_record

Additive (C-016). A protected host is inventoried and watched, but unbork
never writes its desired configuration to it.
"""

import sqlalchemy as sa

from alembic import op

revision = "0065_host_protected"
down_revision = "0064_host_run_rollback_record"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "hosts",
        sa.Column("protected", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("hosts", "protected")
