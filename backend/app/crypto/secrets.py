"""Every stored credential is read and written here (S-004).

SSH private keys, Proxmox, Grafana and Git tokens, Git webhook secrets,
AI provider keys and the SMTP password live in ``encrypted_*`` columns.
Code outside :mod:`app.crypto` never calls the cipher directly: it asks
:func:`reveal` (or :func:`reveal_sync` from synchronous code) for the
plaintext of one column of one row, and writes with :func:`store`.

An extension can register a :class:`SecretProvider` that answers for a
credential from somewhere else (an external secret store). Providers are
asked in registration order with a :class:`SecretRef` naming the row and
column, and with what the column holds; the first that returns a string
wins. ``None`` means "not mine". A provider that owns the reference and
cannot produce it raises :class:`SecretUnavailable`, which reaches the
caller like any other failure to read the credential: there is no
fallback to the stored value. With no provider registered, the stored
value is decrypted with the master key, exactly as before.

Every ciphertext is bound to its place (C-060, SEC-50): the AES-GCM
associated data is ``"<table>:<id>:<column>"`` (:func:`context_for`), so a
blob copied to another row, or to another encrypted column of the same
row, no longer decrypts. That is why :func:`store` needs the row's id:
flush a new row first (:func:`store_new` does it). Blobs written before
the binding are re-encrypted by migration 0073; until the fallback below
is removed, one that is still unbound reads with a warning.

Writes always go to the column. An extension that keeps a credential
elsewhere leaves a placeholder there; this module has no call to write to
an external store. ``scripts/rotate_encryption_key.py`` keeps calling the
cipher directly: it rewrites what is stored and must not ask a provider.

Never log, cache or put a revealed value on an ORM object: keep it in a
local variable, as the callers do.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from cryptography.exceptions import InvalidTag

from app.crypto.encryption import decrypt_ssh_key, encrypt_ssh_key
from app.crypto.key_management import get_master_key

logger = logging.getLogger(__name__)

#: Read a blob that is not bound to its row yet (written before C-060 and
#: missed by the migration, or restored from an old backup), with a
#: warning. Remove in the release after next.
ALLOW_UNBOUND_FALLBACK = True


@dataclass(frozen=True)
class SecretRef:
    """Which credential: the row's table and id, and the column."""

    table: str
    row_id: int
    column: str

    @classmethod
    def of(cls, row: Any, column: str) -> SecretRef:
        row_id = getattr(row, "id", None)
        if row_id is None:
            raise ValueError(f"{type(row).__name__} has no id yet; flush it before {column}")
        return cls(table=row.__tablename__, row_id=int(row_id), column=column)


def context_for(ref: SecretRef) -> str:
    """The associated data binding a ciphertext to *ref*."""
    return f"{ref.table}:{ref.row_id}:{ref.column}"


class SecretUnavailable(RuntimeError):  # noqa: N818 - the public name in the contract
    """A provider owns *ref* and could not produce it."""

    def __init__(self, ref: SecretRef, reason: str) -> None:
        super().__init__(f"{ref.table}.{ref.column} of row {ref.row_id}: {reason}")
        self.ref = ref
        self.reason = reason


@runtime_checkable
class SecretProvider(Protocol):
    name: str

    def resolve(self, ref: SecretRef, stored: bytes | None) -> str | None:
        """The plaintext, or None when this provider does not hold *ref*."""
        ...


_providers: list[SecretProvider] = []


def register_secret_provider(provider: SecretProvider) -> None:
    """Ask *provider* before the built-in decryption. Repeats are ignored."""
    if provider not in _providers:
        _providers.append(provider)
        logger.info("secret provider registered: %s", getattr(provider, "name", provider))


def reset_secret_providers() -> None:
    """Forget every registered provider (tests)."""
    _providers.clear()


def _ask_providers(ref: SecretRef, stored: bytes | None) -> str | None:
    for provider in list(_providers):
        answer = provider.resolve(ref, stored)
        if answer is not None:
            return answer
    return None


def decrypt_bound(stored: bytes, ref: SecretRef, master_key: bytes) -> str:
    """Decrypt a blob bound to *ref*, or an unbound one while the fallback is on.

    A blob bound to another place fails both ways and raises
    :class:`~cryptography.exceptions.InvalidTag`, logged with the place it
    was found (never the value).
    """
    try:
        return decrypt_ssh_key(stored, master_key, context_for(ref))
    except InvalidTag:
        if ALLOW_UNBOUND_FALLBACK:
            try:
                plaintext = decrypt_ssh_key(stored, master_key)
            except InvalidTag:
                pass
            else:
                logger.warning(
                    "%s.%s of row %d is not bound to its row; re-save it or rerun the migration",
                    ref.table,
                    ref.column,
                    ref.row_id,
                )
                return plaintext
        logger.error(
            "%s.%s of row %d does not decrypt here: wrong key, or copied from "
            "another row or column",
            ref.table,
            ref.column,
            ref.row_id,
        )
        raise


def _decrypt(row: Any, column: str, stored: bytes | None) -> str | None:
    if stored is None:
        return None
    return decrypt_bound(stored, SecretRef.of(row, column), get_master_key())


def reveal_sync(row: Any, column: str) -> str | None:
    """The plaintext of *row*.*column*, or None when it is empty.

    For synchronous code. A registered provider runs inline here; async
    code uses :func:`reveal`, which runs providers in a thread.
    """
    stored = getattr(row, column)
    if _providers:
        answer = _ask_providers(SecretRef.of(row, column), stored)
        if answer is not None:
            return answer
    return _decrypt(row, column, stored)


async def reveal(row: Any, column: str) -> str | None:
    """The plaintext of *row*.*column*, or None when it is empty.

    Registered providers may do network I/O, so they run in a thread; the
    built-in decryption is cheap and runs inline.
    """
    stored = getattr(row, column)
    if _providers:
        answer = await asyncio.to_thread(_ask_providers, SecretRef.of(row, column), stored)
        if answer is not None:
            return answer
    return _decrypt(row, column, stored)


def _nullable(row: Any, column: str) -> bool:
    table = getattr(row, "__table__", None)
    return table is None or table.c[column].nullable


def store(row: Any, column: str, plaintext: str | None) -> None:
    """Encrypt *plaintext* into *row*.*column*, bound to the row.

    None clears the column; so does "" on a nullable column (on a NOT NULL
    one an empty string is encrypted, as before). The row needs an id:
    flush a new one first, or use :func:`store_new`.
    """
    if plaintext is None or (plaintext == "" and _nullable(row, column)):
        setattr(row, column, None)
        return
    ref = SecretRef.of(row, column)
    setattr(row, column, encrypt_ssh_key(plaintext, get_master_key(), context_for(ref)))


async def store_new(db: Any, row: Any, column: str, plaintext: str | None) -> None:
    """:func:`store` on a row that may not be inserted yet.

    Adds and flushes *row* first when it has no id, with an empty
    placeholder in a NOT NULL column, so the ciphertext can be bound to
    the id the row gets. Both writes are in the caller's transaction.
    """
    if getattr(row, "id", None) is None:
        if getattr(row, column, None) is None and not _nullable(row, column):
            setattr(row, column, b"")
        db.add(row)
        await db.flush()
    store(row, column, plaintext)
