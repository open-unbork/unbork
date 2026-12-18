import asyncio
import logging
import secrets
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request, Response, status
from fastapi_users import BaseUserManager, FastAPIUsers, IntegerIDMixin, exceptions
from fastapi_users import schemas as fu_schemas
from fastapi_users.authentication import (
    AuthenticationBackend,
    CookieTransport,
    JWTStrategy,
)
from fastapi_users.exceptions import InvalidPasswordException
from fastapi_users.jwt import decode_jwt, generate_jwt
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_object_session

from app.audit.logger import log_action
from app.auth import password_reset
from app.auth.password_policy import PasswordPolicyError, check_password
from app.auth.token_version import VersionedJWTStrategy, bump_token_version
from app.config import settings
from app.db import get_db
from app.models.user import User

_CSRF_COOKIE_NAME = "unbork_csrf"

logger = logging.getLogger(__name__)

# ── Cookie transport — httpOnly for XSS protection ──────────────────────────
cookie_transport = CookieTransport(
    cookie_name="unbork_auth",
    cookie_max_age=settings.security.session_lifetime_seconds,
    cookie_secure=settings.security.cookie_secure,
    cookie_httponly=True,
    cookie_samesite="lax",
    cookie_domain=settings.security.cookie_domain or None,
)


def get_jwt_strategy() -> JWTStrategy:
    """SEC-30: the versioned strategy, so a token can be revoked.

    ``VersionedJWTStrategy`` stamps ``User.token_version`` into the
    token and checks it on every request, which is what makes logout and
    a password change revoke sessions rather than merely forget them.
    """
    return VersionedJWTStrategy(
        secret=settings.security.secret_key,
        lifetime_seconds=settings.security.session_lifetime_seconds,
    )


auth_backend = AuthenticationBackend(
    name="jwt_cookie",
    transport=cookie_transport,
    get_strategy=get_jwt_strategy,
)


# ── User database dependency ─────────────────────────────────────────────────
async def get_user_db(session: AsyncSession = Depends(get_db)):
    yield SQLAlchemyUserDatabase(session, User)  # type: ignore[type-var]  # SQLAlchemy Mapped vs fastapi-users protocol


# ── User manager ─────────────────────────────────────────────────────────────
class UserManager(IntegerIDMixin, BaseUserManager[User, int]):  # type: ignore[type-var]  # SQLAlchemy Mapped vs fastapi-users protocol
    reset_password_token_secret = settings.security.secret_key
    # C-023: a reset link works for one hour. The library default, set here
    # so that a change upstream cannot lengthen it without anyone noticing.
    reset_password_token_lifetime_seconds = password_reset.TOKEN_LIFETIME_SECONDS
    verification_token_secret = settings.security.secret_key

    async def validate_password(
        self,
        password: str,
        user: fu_schemas.UC | User,
    ) -> None:
        """Enforce the password policy on every path through the manager.

        SEC-30. fastapi-users calls this from ``create``, from ``_update``
        (which is what ``PATCH /api/users/me`` and ``PATCH
        /api/users/{id}`` reach) and from ``reset_password``. The rule
        used to live only on the ``UserCreate`` schema, so every one of
        those paths skipped it — a user could set a one-character
        password on themselves.

        The admin endpoints in ``app/api/admin_users.py`` build ``User``
        rows directly and never come through here, so they call
        ``check_password`` themselves.
        """
        try:
            check_password(password, email=getattr(user, "email", None))
        except PasswordPolicyError as exc:
            raise InvalidPasswordException(reason=str(exc)) from exc

    async def create(
        self,
        user_create: fu_schemas.UC,
        safe: bool = False,
        request: Request | None = None,
    ) -> User:
        """Create a user, atomically promoting the first one to superuser.

        The advisory lock at key 8675309 serialises concurrent first-register
        attempts across processes.  The lock is acquired on the same session
        that fastapi-users uses to INSERT the user row, so the lock, the count
        check, and the INSERT all live in a single transaction.  If anything
        raises after the lock is acquired but before the commit, the whole
        transaction rolls back and no half-created user persists.

        Callers pass ``safe=False`` so that the promotion below survives —
        fastapi-users' ``safe=True`` path routes through
        ``create_update_dict()``, which strips ``is_superuser`` /
        ``is_active`` / ``is_verified`` and would therefore also strip the
        flag this method just set.  Because ``safe=False`` otherwise honours
        those fields straight from the request body, privilege flags are
        reset from client input *first* and only then decided here.  The
        registration endpoint refuses once any user exists, so this is
        defence in depth rather than a live hole — but the request body must
        never be what decides privilege.
        """
        session = self.user_db.session
        # Neutralise anything the client put in the body before deciding.
        user_create.is_superuser = False  # type: ignore[attr-defined]
        user_create.is_verified = False  # type: ignore[attr-defined]
        # Advisory lock serialises concurrent registrations (same key as the
        # former on_after_register path and the auth_setup outer gate).
        await session.execute(text("SELECT pg_advisory_xact_lock(8675309)"))
        result = await session.execute(select(func.count()).select_from(User))
        count = result.scalar_one()
        if count == 0:
            user_create.is_superuser = True  # type: ignore[attr-defined]
            user_create.is_verified = True  # type: ignore[attr-defined]
            logger.info("First registration detected — will promote to superuser.")
        return await super().create(user_create, safe=safe, request=request)

    async def authenticate(self, credentials):
        """Password login, refusing accounts that have no password.

        Today every account has one. An extension that signs users in
        through a directory (SSO) can make ``hashed_password`` NULL, and
        the hasher would raise on that instead of answering "no". The
        hasher still runs, so the answer takes as long as a wrong password.
        """
        try:
            user = await self.get_by_email(credentials.username)
        except exceptions.UserNotExists:
            user = None
        if user is not None and not user.hashed_password:
            self.password_helper.hash(credentials.password)
            return None
        return await super().authenticate(credentials)

    async def update(
        self,
        user_update: fu_schemas.UU,
        user: User,
        safe: bool = False,
        request: Request | None = None,
    ) -> User:
        """Require the current password when a user changes their own.

        fastapi-users calls this with ``safe=True`` from ``PATCH
        /api/users/me`` and with ``safe=False`` from the superuser-only
        ``PATCH /api/users/{id}``. Only the self-service path asks for
        the old password: an administrator resetting somebody else's
        password cannot know it, and is already gated on their own role.

        ``current_password`` is never stored. It is dropped from the
        update before fastapi-users turns the body into column writes.
        """
        # C-030: an API token never changes its owner's account (password,
        # email, name): only a signed-in person does.
        if getattr(user, "_api_token", None) is not None:
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="token_cannot_manage_tokens")
        fields = user_update.model_dump(exclude_unset=True)
        current = fields.pop("current_password", None)
        # Privilege is never self-service: a role comes from an admin, and
        # is_superuser only mirrors it.
        fields.pop("is_superuser", None)
        if safe and fields.get("password"):
            # Policy first, so a too-short password is reported as that
            # rather than hidden behind a wrong current password.
            await self.validate_password(fields["password"], user)
            verified = False
            if current and user.hashed_password:
                verified, _ = self.password_helper.verify_and_update(current, user.hashed_password)
            if not verified:
                raise InvalidPasswordException(reason="Current password is incorrect")
        user_update = type(user_update).model_validate(fields)
        return await super().update(user_update, user, safe=safe, request=request)

    async def on_after_login(
        self,
        user: User,
        request: Request | None = None,
        response: Response | None = None,
    ) -> None:
        """Set the double-submit CSRF cookie alongside the auth cookie."""
        await self.user_db.update(user, {"last_login_at": datetime.now(UTC)})
        if response is None:
            return
        token = secrets.token_urlsafe(settings.security.csrf_token_bytes)
        response.set_cookie(
            _CSRF_COOKIE_NAME,
            token,
            max_age=settings.security.session_lifetime_seconds,
            path="/",
            domain=settings.security.cookie_domain or None,
            secure=settings.security.cookie_secure,
            httponly=False,
            samesite="lax",
        )
        logger.debug("CSRF cookie set for user %d.", user.id)

    async def on_after_update(
        self,
        user: User,
        update_dict: dict,
        request: Request | None = None,
    ) -> None:
        """SEC-30: a password change revokes every existing session.

        Reached by ``PATCH /api/users/me`` and ``PATCH /api/users/{id}``.
        Before this, changing a password left a cookie somebody had
        already copied valid for up to ``session_lifetime_seconds`` —
        which makes "change your password" useless as a response to a
        suspected compromise, the one situation it exists for.

        This signs the user out of their current browser too. That is
        the intended behaviour and worth the friction: the alternative
        is deciding which of several indistinguishable sessions is the
        "real" one.
        """
        if "password" in update_dict and update_dict["password"]:
            # The user chose this one, so an administrator-set password
            # no longer needs replacing. Committed by the bump below.
            user.must_change_password = False
            await bump_token_version(user)
            logger.info("User %d changed password — existing sessions revoked.", user.id)

    async def on_after_register(self, user: User, request: Request | None = None):
        logger.info("User %d (%s) registered.", user.id, user.email)

    async def forgot_password(self, user: User, request: Request | None = None) -> None:
        """C-023: start a reset without saying whether the account exists.

        The route answers 202 for any address. The parent hashes the
        password hash into the token right here, which costs a known
        account tens of milliseconds an unknown one does not: a timing
        oracle. So the token is built, and the email sent, in a background
        task, and this returns as fast as the unknown-address path does.

        Inactive and directory-only accounts (no local password) get
        nothing; the parent would fail hashing ``None`` for the latter.
        """
        if not user.is_active or not user.hashed_password:
            return
        user_id, email, hashed = user.id, user.email, user.hashed_password

        async def _issue() -> None:
            fingerprint = await asyncio.to_thread(self.password_helper.hash, hashed)
            token = generate_jwt(
                {
                    "sub": str(user_id),
                    "password_fgpt": fingerprint,
                    "aud": self.reset_password_token_audience,
                },
                self.reset_password_token_secret,
                self.reset_password_token_lifetime_seconds,
            )
            await password_reset.send_reset_link(user_id, email, token)

        password_reset.schedule(_issue)

    async def reset_password(
        self, token: str, password: str, request: Request | None = None
    ) -> User:
        """The parent's ``reset_password``, with both hashes off the event loop.

        Checking the token's password fingerprint and hashing the new
        password each take tens of milliseconds of CPU; on the event loop
        they stalled every other request meanwhile (C-068, PR-36). The steps
        and the errors are the parent's (fastapi-users 15), except that an
        account with no local password is an invalid token instead of an
        exception in the hasher.
        """
        import jwt  # noqa: PLC0415

        try:
            data = decode_jwt(
                token, self.reset_password_token_secret, [self.reset_password_token_audience]
            )
            fingerprint = data["password_fgpt"]
            user_id = self.parse_id(data["sub"])
        except (jwt.PyJWTError, KeyError, exceptions.InvalidID):
            raise exceptions.InvalidResetPasswordToken() from None
        user = await self.get(user_id)
        if not user.hashed_password:
            raise exceptions.InvalidResetPasswordToken()
        valid, _ = await asyncio.to_thread(
            self.password_helper.verify_and_update, user.hashed_password, fingerprint
        )
        if not valid:
            raise exceptions.InvalidResetPasswordToken()
        if not user.is_active:
            raise exceptions.UserInactive()
        await self.validate_password(password, user)
        hashed = await asyncio.to_thread(self.password_helper.hash, password)
        updated = await self.user_db.update(user, {"hashed_password": hashed})
        await self.on_after_reset_password(user, request)
        return updated

    async def on_after_forgot_password(
        self, user: User, token: str, request: Request | None = None
    ):
        # Not reached by the route (``forgot_password`` above sends from a
        # background task), kept so a direct caller of the parent still
        # mails the link rather than dropping it. Never log ``token``.
        await password_reset.send_reset_link(user.id, user.email, token)

    async def on_after_reset_password(self, user: User, request: Request | None = None) -> None:
        """C-023: a reset ends every session, like a password change.

        ``reset_password`` writes through ``_update``, not ``update``, so
        ``on_after_update`` does not run for it.
        """
        user.must_change_password = False
        session = async_object_session(user)
        if session is not None:
            await log_action(
                session,
                "password_reset",
                "user",
                entity_id=user.id,
                user_id=user.id,
                after_state={"via": "email"},
            )
        # Commits the flag and the audit row with the new generation.
        await bump_token_version(user)
        logger.info("User %d reset their password by email; sessions revoked.", user.id)

    async def on_after_request_verify(self, user: User, token: str, request: Request | None = None):
        logger.info("Verification requested for user %d.", user.id)


async def get_user_manager(user_db: SQLAlchemyUserDatabase = Depends(get_user_db)):
    yield UserManager(user_db)


# ── FastAPIUsers instance ────────────────────────────────────────────────────
# C-030: the session cookie first, then ``Authorization: Bearer`` with an
# API token. No login router exists for the second backend.
from app.auth.api_tokens import api_token_backend  # noqa: E402

fastapi_users = FastAPIUsers[User, int](get_user_manager, [auth_backend, api_token_backend])  # type: ignore[type-var]  # SQLAlchemy Mapped vs fastapi-users protocol

current_active_user = fastapi_users.current_user(active=True)
current_superuser = fastapi_users.current_user(active=True, superuser=True)
