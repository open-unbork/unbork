"""AI commands claim their host in the per-host queue.

Revision ID: 0071_ai_host_claims
Revises: 0070_action_host_run_results

Additive (C-021). One row per mutating AI command while it runs;
``check_host_busy`` reads a ``running`` row as the host being busy. At
most one running claim per host (partial unique index).
"""

import sqlalchemy as sa

from alembic import op

revision = "0071_ai_host_claims"
down_revision = "0070_action_host_run_results"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_host_claims",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("ai_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "host_id", sa.Integer(), sa.ForeignKey("hosts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "tool_call_id",
            sa.Integer(),
            sa.ForeignKey("ai_tool_calls.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_ai_host_claims_session_id", "ai_host_claims", ["session_id"])
    # For the foreign keys' cascades (a host or a session's tool calls
    # deleted); the partial unique index below covers running rows only.
    op.create_index("ix_ai_host_claims_host_id", "ai_host_claims", ["host_id"])
    op.create_index(
        "ix_ai_host_claims_tool_call_id",
        "ai_host_claims",
        ["tool_call_id"],
        postgresql_where=sa.text("tool_call_id IS NOT NULL"),
    )
    op.create_index(
        "uq_ai_host_claims_host_running",
        "ai_host_claims",
        ["host_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("uq_ai_host_claims_host_running", table_name="ai_host_claims")
    op.drop_index("ix_ai_host_claims_tool_call_id", table_name="ai_host_claims")
    op.drop_index("ix_ai_host_claims_host_id", table_name="ai_host_claims")
    op.drop_index("ix_ai_host_claims_session_id", table_name="ai_host_claims")
    op.drop_table("ai_host_claims")
