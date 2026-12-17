"""API tokens: a credential a script sends as ``Authorization: Bearer``.

A token belongs to a user and acts as that user (D-33), never with more
rights: ``permissions`` can only narrow what the owner holds, and the
narrowing is applied after the permission resolver answers
(:func:`app.auth.permissions.permissions_for`). Only a SHA-256 of the
token is stored. The plaintext is shown once, when it is created.
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class ApiToken(Base):
    __tablename__ = "api_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    #: The first characters of the token (``unb_`` and eight more), shown in
    #: lists so a person can tell their tokens apart. Not enough to use.
    token_prefix: Mapped[str] = mapped_column(String(12))
    #: ``sha256(token).hexdigest()``. The token carries 256 bits of entropy,
    #: so a fast hash is right here; the password hasher would only add
    #: latency to every request.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    #: The permissions the token is limited to, or NULL for everything its
    #: owner holds.
    permissions: Mapped[list[str] | None] = mapped_column(JSONB, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
