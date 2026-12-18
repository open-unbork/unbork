"""Bind every stored secret to its row and column (C-060, SEC-50).

Revision ID: 0073_bind_secrets_to_rows
Revises: 0072_api_tokens

Re-encrypts each blob in the seven encrypted columns with the AES-GCM
associated data ``"<table>:<id>:<column>"``, so a ciphertext copied to
another row or column no longer decrypts. Needs the encryption key the
application uses (``security.encryption_key``). Idempotent: a blob that
already decrypts bound is left alone. All in the migration's
transaction, so an interruption or a blob that decrypts neither way
(a wrong key) leaves every row as it was.

``downgrade()`` re-encrypts without the binding, for the previous
release. The column list is written out here on purpose: models change
after a migration is written.
"""

from __future__ import annotations

import logging

import sqlalchemy as sa

from alembic import op

revision = "0073_bind_secrets_to_rows"
down_revision = "0072_api_tokens"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

#: (table, column) for every encrypted column as of this revision.
COLUMNS: tuple[tuple[str, str], ...] = (
    ("ssh_keys", "encrypted_private_key"),
    ("proxmox_nodes", "encrypted_token_secret"),
    ("git_repositories", "encrypted_https_token"),
    ("git_repositories", "encrypted_webhook_secret"),
    ("grafana_instances", "encrypted_token"),
    ("ai_providers", "encrypted_api_key"),
    ("smtp_settings", "encrypted_password"),
)


def _rows(conn, table: str, column: str):
    return conn.execute(
        sa.text(f"SELECT id, {column} FROM {table} WHERE {column} IS NOT NULL")  # nosec B608 - literals above
    ).all()


def _master_key() -> bytes:
    from app.config import settings
    from app.key_format import decode_master_key

    if not settings.security.encryption_key:
        raise RuntimeError(
            "0073_bind_secrets_to_rows needs security.encryption_key to re-encrypt stored secrets"
        )
    return decode_master_key(settings.security.encryption_key)


def _rewrite(conn, key: bytes, *, bind: bool) -> dict[str, int]:
    from cryptography.exceptions import InvalidTag

    from app.crypto.encryption import decrypt_ssh_key, encrypt_ssh_key

    counts: dict[str, int] = {}
    for table, column in COLUMNS:
        changed = 0
        for row_id, blob in _rows(conn, table, column):
            blob = bytes(blob)
            if not blob:
                continue
            context = f"{table}:{row_id}:{column}"
            try:
                plaintext = decrypt_ssh_key(blob, key, context)
                if bind:
                    continue  # already bound
            except InvalidTag:
                try:
                    plaintext = decrypt_ssh_key(blob, key)
                except InvalidTag:
                    raise RuntimeError(
                        f"{table}.{column} of row {row_id} decrypts neither bound nor "
                        "unbound with the configured encryption key; nothing was changed"
                    ) from None
                if not bind:
                    continue  # already unbound
            new = encrypt_ssh_key(plaintext, key, context if bind else "")
            conn.execute(
                sa.text(f"UPDATE {table} SET {column} = :blob WHERE id = :id"),  # nosec B608
                {"blob": new, "id": row_id},
            )
            changed += 1
        counts[f"{table}.{column}"] = changed
    return counts


def bind_all(conn, key: bytes) -> dict[str, int]:
    return _rewrite(conn, key, bind=True)


def unbind_all(conn, key: bytes) -> dict[str, int]:
    return _rewrite(conn, key, bind=False)


def _any_secret(conn) -> bool:
    return any(_rows(conn, t, c) for t, c in COLUMNS)


def upgrade() -> None:
    conn = op.get_bind()
    if not _any_secret(conn):
        return
    counts = bind_all(conn, _master_key())
    for name, n in counts.items():
        logger.info("bound %d secret(s) in %s", n, name)


def downgrade() -> None:
    conn = op.get_bind()
    if not _any_secret(conn):
        return
    counts = unbind_all(conn, _master_key())
    for name, n in counts.items():
        logger.info("unbound %d secret(s) in %s", n, name)
