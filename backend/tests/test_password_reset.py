"""Password reset by email (C-023)."""

from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi_users.password import PasswordHelper
from sqlalchemy import select

from app.auth import password_reset
from app.models.audit_log import AuditLog
from app.models.user import User
from app.notifications.email import SMTPConfig, SMTPSendError
from tests.conftest import _CsrfAutoTransport

OLD = "OldPassword1!-long-enough"
NEW = "NewPassword2!-long-enough"
PUBLIC_URL = "https://unbork.example.com"
CONFIG = SMTPConfig(
    host="mail.example.com",
    port=25,
    tls_mode="none",
    username=None,
    password=None,
    from_address="unbork@example.com",
)


@pytest.fixture
def outbox(monkeypatch):
    """Every email the reset path would send, with SMTP and the URL set."""
    sent: list = []

    def fake_send(config, emails):
        sent.extend(emails)
        return [None for _ in emails]

    async def settings():
        return password_reset.MailSettings(config=CONFIG, public_url=PUBLIC_URL)

    monkeypatch.setattr(password_reset, "send", fake_send)
    monkeypatch.setattr(password_reset, "_mail_settings", settings)
    return sent


async def _user(db, *, password: str | None = OLD, active: bool = True, **extra) -> User:
    user = User(
        email=f"reset_{uuid.uuid4().hex[:8]}@test.com",
        hashed_password=PasswordHelper().hash(password) if password else None,
        is_active=active,
        is_verified=True,
        role="operator",
        **extra,
    )
    db.add(user)
    await db.flush()
    return user


async def _forgot(client, email: str) -> httpx.Response:
    resp = await client.post("/api/auth/forgot-password", json={"email": email})
    await password_reset.drain()
    return resp


def _token(email_message) -> str:
    link = next(line for line in email_message.body.splitlines() if line.startswith("https://"))
    return parse_qs(urlparse(link).fragment)["token"][0]


async def _login(app, email: str, password: str) -> httpx.AsyncClient | None:
    c = httpx.AsyncClient(
        transport=_CsrfAutoTransport(app=app), base_url="http://testserver", follow_redirects=True
    )
    resp = await c.post("/api/auth/jwt/login", data={"username": email, "password": password})
    if resp.status_code not in (200, 204):
        await c.aclose()
        return None
    return c


class TestForgot:
    async def test_a_known_address_gets_one_link(self, client, db, outbox):
        user = await _user(db)
        resp = await _forgot(client, user.email)
        assert resp.status_code == 202
        assert len(outbox) == 1
        email = outbox[0]
        assert email.to == user.email
        # In the fragment, so no server or proxy log ever sees it.
        assert f"{PUBLIC_URL}/reset-password#token=" in email.body
        assert "works once" in email.body
        assert "60 minutes" in email.body

    @pytest.mark.parametrize("case", ["unknown", "inactive", "directory"])
    async def test_nobody_else_gets_mail_and_the_answer_is_the_same(self, client, db, outbox, case):
        if case == "unknown":
            email = f"nobody_{uuid.uuid4().hex[:8]}@test.com"
        elif case == "inactive":
            email = (await _user(db, active=False)).email
        else:
            email = (await _user(db, password=None)).email
        resp = await _forgot(client, email)
        assert resp.status_code == 202
        assert resp.content == b"null"
        assert outbox == []

    async def test_without_mail_settings_nothing_is_sent(self, client, db, monkeypatch, caplog):
        sent: list = []
        monkeypatch.setattr(password_reset, "send", lambda c, e: sent.extend(e) or [None])

        async def none():
            return None

        monkeypatch.setattr(password_reset, "_mail_settings", none)
        user = await _user(db)
        with caplog.at_level(logging.WARNING, logger="app.auth.password_reset"):
            resp = await _forgot(client, user.email)
        assert resp.status_code == 202
        assert sent == []
        assert "not configured" in caplog.text

    async def test_the_real_settings_need_smtp_and_the_public_url(self, db, monkeypatch):
        from app.models.app_setting import AppSetting
        from app.notifications.models import SMTPSettings
        from app.settings_service import invalidate_cache

        @asynccontextmanager
        async def shared():
            yield db

        monkeypatch.setattr("app.db.AsyncSessionLocal", shared)
        invalidate_cache()
        assert await password_reset._mail_settings() is None

        db.add(
            SMTPSettings(
                id=1,
                enabled=True,
                host="mail.example.com",
                port=25,
                tls_mode="none",
                from_address="unbork@example.com",
            )
        )
        await db.flush()
        assert await password_reset._mail_settings() is None  # no public URL yet

        db.add(AppSetting(key="notifications.public_url", value=PUBLIC_URL + "/"))
        await db.flush()
        invalidate_cache()
        mail = await password_reset._mail_settings()
        assert mail is not None
        assert mail.public_url == PUBLIC_URL
        assert mail.config.host == "mail.example.com"
        invalidate_cache()  # the rows roll back; the cached URL must not outlive them

    async def test_an_smtp_failure_is_logged_not_raised(self, client, db, monkeypatch, caplog):
        def broken(config, emails):
            raise SMTPSendError("could not connect: refused")

        async def settings():
            return password_reset.MailSettings(config=CONFIG, public_url=PUBLIC_URL)

        monkeypatch.setattr(password_reset, "send", broken)
        monkeypatch.setattr(password_reset, "_mail_settings", settings)
        user = await _user(db)
        with caplog.at_level(logging.WARNING, logger="app.auth.password_reset"):
            resp = await _forgot(client, user.email)
        assert resp.status_code == 202
        assert "could not connect" in caplog.text

    async def test_the_response_does_not_wait_for_the_send(self, client, db, monkeypatch):
        """The token and the mail are made after the 202, so a known address
        answers no slower than an unknown one."""
        started: list = []

        async def slow(user_id, to, token):
            started.append(to)

        monkeypatch.setattr(password_reset, "send_reset_link", slow)
        user = await _user(db)
        resp = await client.post("/api/auth/forgot-password", json={"email": user.email})
        assert resp.status_code == 202
        assert started == []  # nothing ran on the request path
        await password_reset.drain()
        assert started == [user.email]


class TestReset:
    async def test_the_link_sets_a_new_password_and_ends_sessions(self, app, client, db, outbox):
        user = await _user(db, must_change_password=True)
        before = user.token_version or 0
        old_session = await _login(app, user.email, OLD)
        assert old_session is not None
        assert (await old_session.get("/api/users/me")).status_code == 200

        await _forgot(client, user.email)
        resp = await client.post(
            "/api/auth/reset-password", json={"token": _token(outbox[0]), "password": NEW}
        )
        assert resp.status_code == 200
        assert "set-cookie" not in {k.lower() for k in resp.headers}  # signs nobody in

        await db.refresh(user)
        assert user.must_change_password is False
        assert user.token_version == before + 1
        assert (await old_session.get("/api/users/me")).status_code == 401
        await old_session.aclose()

        assert await _login(app, user.email, OLD) is None
        fresh = await _login(app, user.email, NEW)
        assert fresh is not None
        await fresh.aclose()

        rows = (
            (
                await db.execute(
                    select(AuditLog).where(
                        AuditLog.action == "password_reset", AuditLog.entity_id == user.id
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].after_state == {"via": "email"}
        assert rows[0].user_id == user.id

    async def test_a_link_works_once(self, client, db, outbox):
        user = await _user(db)
        await _forgot(client, user.email)
        token = _token(outbox[0])
        first = await client.post(
            "/api/auth/reset-password", json={"token": token, "password": NEW}
        )
        assert first.status_code == 200
        again = await client.post(
            "/api/auth/reset-password", json={"token": token, "password": NEW + "x"}
        )
        assert again.status_code == 400
        assert again.json()["detail"] == "RESET_PASSWORD_BAD_TOKEN"

    async def test_both_hashes_run_off_the_event_loop(self, client, db, outbox):
        """C-068 (PR-36): checking the fingerprint and hashing the new
        password each block for tens of milliseconds."""
        import asyncio

        user = await _user(db)
        await _forgot(client, user.email)
        token = _token(outbox[0])
        real = asyncio.to_thread
        offloaded: list[str] = []

        async def spy(fn, *args, **kwargs):
            offloaded.append(getattr(fn, "__name__", repr(fn)))
            return await real(fn, *args, **kwargs)

        with patch("app.auth.users.asyncio.to_thread", new=spy):
            ok = await client.post(
                "/api/auth/reset-password", json={"token": token, "password": NEW}
            )
        assert ok.status_code == 200
        assert offloaded == ["verify_and_update", "hash"]

    async def test_an_expired_link_is_refused(self, client, db, outbox, monkeypatch):
        from app.auth.users import UserManager

        monkeypatch.setattr(UserManager, "reset_password_token_lifetime_seconds", -10)
        user = await _user(db)
        await _forgot(client, user.email)
        resp = await client.post(
            "/api/auth/reset-password", json={"token": _token(outbox[0]), "password": NEW}
        )
        assert resp.status_code == 400
        assert resp.json()["detail"] == "RESET_PASSWORD_BAD_TOKEN"

    def test_the_lifetime_is_one_hour(self):
        from app.auth.users import UserManager

        assert UserManager.reset_password_token_lifetime_seconds == 3600

    async def test_a_weak_password_is_refused_and_the_link_still_works(self, client, db, outbox):
        user = await _user(db)
        await _forgot(client, user.email)
        token = _token(outbox[0])
        weak = await client.post("/api/auth/reset-password", json={"token": token, "password": "a"})
        assert weak.status_code == 400
        assert weak.json()["detail"]["code"] == "RESET_PASSWORD_INVALID_PASSWORD"
        ok = await client.post("/api/auth/reset-password", json={"token": token, "password": NEW})
        assert ok.status_code == 200

    async def test_a_forged_token_is_refused(self, client, db):
        resp = await client.post(
            "/api/auth/reset-password", json={"token": "not-a-token", "password": NEW}
        )
        assert resp.status_code == 400

    async def test_the_token_is_not_logged_or_audited(self, client, db, outbox, caplog):
        user = await _user(db)
        with caplog.at_level(logging.DEBUG):
            await _forgot(client, user.email)
            token = _token(outbox[0])
            await client.post("/api/auth/reset-password", json={"token": token, "password": NEW})
        assert token not in caplog.text
        for record in caplog.records:
            assert token not in str(record.args)
        rows = (await db.execute(select(AuditLog))).scalars().all()
        assert all(token not in f"{r.before_state}{r.after_state}" for r in rows)


class TestThrottle:
    def test_forgot_password_has_the_per_account_budget(self):
        from app.auth.login_paths import is_password_login_path

        assert is_password_login_path("/api/auth/forgot-password")
        assert not is_password_login_path("/api/auth/reset-password")

    async def test_repeated_requests_for_one_address_are_refused(self):
        from app.main import _LoginRateLimitMiddleware

        reached: list = []

        async def inner(scope, receive, send):
            reached.append(scope["path"])
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})

        class TwoPerAccount:
            def __init__(self):
                self.hits: dict = {}

            def hit(self, key):
                self.hits[key] = self.hits.get(key, 0) + 1
                return self.hits[key] <= 2

        mw = _LoginRateLimitMiddleware(inner, login_limiter=TwoPerAccount())
        statuses = []
        for _ in range(3):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=mw), base_url="http://t"
            ) as c:
                resp = await c.post(
                    "/api/auth/forgot-password",
                    json={"email": "Alice@Example.com"},
                )
                statuses.append(resp.status_code)
        assert statuses[-1] == 429
        assert len(reached) == 2

    async def test_reset_password_goes_through_the_general_limiter(self):
        from app.main import _WSafeSlowAPI

        seen: list = []

        async def plain(scope, receive, send):
            seen.append("exempt")

        async def limited(scope, receive, send):
            seen.append("limited")

        wrapper = _WSafeSlowAPI(plain)
        wrapper._http_app = limited
        scope = {"type": "http", "path": "/api/auth/reset-password", "method": "POST"}
        await wrapper(scope, None, None)
        assert seen == ["limited"]
