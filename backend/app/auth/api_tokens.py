"""Bearer authentication with API tokens (C-030).

A script sends ``Authorization: Bearer unb_...``. :class:`ApiTokenStrategy`
hashes the value, finds the row, refuses it when it is revoked or expired,
and loads the owner. The owner then goes through ``require()`` exactly as
a browser session would: an inactive owner is refused by fastapi-users,
``must_change_password`` still applies, and the permission resolver
answers first. :func:`app.auth.permissions.permissions_for` then narrows
the answer to the token's ``permissions`` when it has any.

The token in use rides on the user object as ``_api_token`` for the rest
of the request, so routes can tell a token request from a session
(``token_in_use``). The cookie strategy clears it, because the test
session (and any code that reuses an identity map) can hand the same
``User`` object to a later cookie request.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from datetime import UTC, datetime, timedelta

from fastapi_users import models
from fastapi_users.authentication import AuthenticationBackend, BearerTransport
from fastapi_users.authentication.strategy import Strategy
from fastapi_users.manager import BaseUserManager
from sqlalchemy import or_, select, update

from app.models.api_token import ApiToken

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "unb_"  # nosec B105 - a public prefix, not a secret
#: Characters of the token kept for display: ``unb_`` and eight more.
SHOWN_PREFIX_LEN = 12
#: ``last_used_at`` is written at most this often per token.
LAST_USED_RESOLUTION = timedelta(minutes=1)

#: Error code for a token trying to manage tokens or its owner's password.
TOKEN_CANNOT_MANAGE_TOKENS = "token_cannot_manage_tokens"  # nosec B105 - an error code


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_token() -> tuple[str, str, str]:
    """A new token: ``(plaintext, shown prefix, sha256 hex)``."""
    plaintext = TOKEN_PREFIX + secrets.token_urlsafe(32)
    return plaintext, plaintext[:SHOWN_PREFIX_LEN], hash_token(plaintext)


def token_in_use(user: object) -> ApiToken | None:
    """The token that authenticated this request, or None for a session."""
    return getattr(user, "_api_token", None)


def is_usable(row: ApiToken, now: datetime | None = None) -> bool:
    now = now or datetime.now(UTC)
    if row.revoked_at is not None:
        return False
    return row.expires_at is None or row.expires_at > now


#: When this process last recorded each token's use. Concurrent requests
#: with one token then open one extra session a minute between them, not
#: one each (every request already holds a pool connection).
_touched: dict[int, datetime] = {}


async def _touch(token_id: int, now: datetime) -> None:
    """Record a use, at most once a minute, in a session of its own.

    The request's session is never committed on a GET, so the write would
    be lost there. A failure here never refuses the request.
    """
    from app.db import AsyncSessionLocal  # noqa: PLC0415 - engine set up at import

    try:
        async with AsyncSessionLocal() as session:
            await session.execute(
                update(ApiToken)
                .where(ApiToken.id == token_id)
                .where(
                    or_(
                        ApiToken.last_used_at.is_(None),
                        ApiToken.last_used_at < now - LAST_USED_RESOLUTION,
                    )
                )
                .values(last_used_at=now)
            )
            await session.commit()
    except Exception:
        logger.warning("could not record the use of API token %d", token_id, exc_info=True)


class ApiTokenStrategy(Strategy[models.UP, models.ID]):
    """Reads ``unb_`` tokens. Tokens are never issued through a login route."""

    async def read_token(
        self, token: str | None, user_manager: BaseUserManager[models.UP, models.ID]
    ) -> models.UP | None:
        if not token or not token.startswith(TOKEN_PREFIX):
            return None
        session = user_manager.user_db.session  # type: ignore[attr-defined]
        row = (
            await session.execute(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
        ).scalar_one_or_none()
        now = datetime.now(UTC)
        if row is None or not is_usable(row, now):
            return None
        user = await session.get(user_manager.user_db.user_table, row.user_id)  # type: ignore[attr-defined]
        if user is None:
            return None
        user._api_token = row  # noqa: SLF001 - read through token_in_use()
        stale = now - LAST_USED_RESOLUTION
        seen = _touched.get(row.id)
        db_stale = row.last_used_at is None or row.last_used_at < stale
        if db_stale and (seen is None or seen < stale):
            _touched[row.id] = now
            await _touch(row.id, now)
        return user

    async def write_token(self, user: models.UP) -> str:
        raise NotImplementedError("API tokens are created through /api/users/me/tokens")

    async def destroy_token(self, token: str, user: models.UP) -> None:
        raise NotImplementedError("API tokens are revoked through /api/users/me/tokens")


bearer_transport = BearerTransport(tokenUrl="auth/jwt/login")


def get_api_token_strategy() -> ApiTokenStrategy:
    return ApiTokenStrategy()


api_token_backend = AuthenticationBackend(
    name="api_token",
    transport=bearer_transport,
    get_strategy=get_api_token_strategy,
)
