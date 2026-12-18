"""Index sync jobs and action runs by creation time.

C-077. The run stream (``GET /api/activity/runs``), ``GET /api/actions/runs``
and the Overview read the newest rows of both tables. ``action_runs`` had no
index that starts with ``created_at`` (only ``(status, created_at)``), so
"the newest 50" sorted the whole table; ``sync_jobs`` was read by id. With
``(created_at, id)`` each side of the stream is an index walk that stops at
the page.

Built ``CONCURRENTLY`` like 0034, for the same reason: these tables are
allowed to get large, and a plain build blocks writes. A concurrent build
that fails leaves an INVALID index under its name, which ``IF NOT EXISTS``
would then keep for good, so a rerun drops an invalid one first.
Additive; the downgrade drops only these two.

Revision ID: 0074_run_stream_indexes
Revises: 0073_bind_secrets_to_rows
"""

import sqlalchemy as sa

from alembic import op

revision = "0074_run_stream_indexes"
down_revision = "0073_bind_secrets_to_rows"
branch_labels = None
depends_on = None

_INDEXES = (
    ("ix_action_runs_created_id", "action_runs", "(created_at, id)"),
    ("ix_sync_jobs_created_id", "sync_jobs", "(created_at, id)"),
)


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, table, columns in _INDEXES:
            invalid = op.get_bind().execute(
                sa.text(
                    "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                    "WHERE c.relname = :name AND NOT i.indisvalid"
                ),
                {"name": name},
            )
            if invalid.first() is not None:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} {columns}")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, _table, _columns in reversed(_INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
