"""API tokens (C-030): bearer authentication, narrowing, CSRF, management."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi_users.password import PasswordHelper
from httpx import ASGITransport
from sqlalchemy import select

from app.auth.api_tokens import generate_token, hash_token
from app.models.api_token import ApiToken
from app.models.audit_log import AuditLog
from app.models.user import User
from tests.conftest import _CsrfAutoTransport

pytestmark = pytest.mark.integration

PASSWORD = "TestPass1!-long-enough"


async def _user(db, role="viewer", **kw) -> User:
    fields = {
        "email": f"tok_{uuid.uuid4().hex[:8]}@test.com",
        "hashed_password": PasswordHelper().hash(PASSWORD),
        "is_active": True,
        "is_superuser": role == "admin",
        "role": role,
        "is_verified": True,
    }
    user = User(**{**fields, **kw})
    db.add(user)
    await db.flush()
    return user


async def _token(db, user, *, permissions=None, expires_at=None, revoked_at=None) -> str:
    plaintext, prefix, digest = generate_token()
    db.add(
        ApiToken(
            user_id=user.id,
            name="t",
            token_prefix=prefix,
            token_hash=digest,
            permissions=permissions,
            expires_at=expires_at,
            revoked_at=revoked_at,
        )
    )
    await db.flush()
    return plaintext


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _session_client(app, user, *, csrf=True) -> httpx.AsyncClient:
    transport = _CsrfAutoTransport(app=app) if csrf else ASGITransport(app=app)
    c = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    resp = await c.post("/api/auth/jwt/login", data={"username": user.email, "password": PASSWORD})
    assert resp.status_code in (200, 204), resp.text
    return c


class TestBearerAuthentication:
    async def test_viewer_token_reads_but_cannot_sync(self, db, external_client):
        token = await _token(db, await _user(db, "viewer"))
        assert (await external_client.get("/api/hosts", headers=_bearer(token))).status_code == 200
        resp = await external_client.post("/api/sync/hosts/1/bulk", headers=_bearer(token), json={})
        assert resp.status_code == 403
        assert "sync.run" in resp.json()["detail"]

    async def test_limited_token_is_narrower_than_its_owner(self, db, external_client):
        token = await _token(db, await _user(db, "operator"), permissions=["hosts.view"])
        assert (await external_client.get("/api/hosts", headers=_bearer(token))).status_code == 200
        resp = await external_client.post("/api/sync/hosts/1/bulk", headers=_bearer(token), json={})
        assert resp.status_code == 403
        me = (await external_client.get("/api/users/me", headers=_bearer(token))).json()
        assert me["permissions"] == ["hosts.view"]

    async def test_unlimited_operator_token_passes_the_permission_check(self, db, external_client):
        token = await _token(db, await _user(db, "operator"))
        resp = await external_client.post(
            "/api/sync/hosts/999999/bulk", headers=_bearer(token), json={}
        )
        # Past CSRF and require(); the host does not exist.
        assert resp.status_code in (404, 422)

    @pytest.mark.parametrize("kind", ["revoked", "expired", "inactive", "garbage", "unprefixed"])
    async def test_unusable_tokens_are_refused(self, db, external_client, kind):
        now = datetime.now(UTC)
        user = await _user(db, "admin", **({"is_active": False} if kind == "inactive" else {}))
        if kind == "garbage":
            token = "unb_" + "x" * 43
        elif kind == "unprefixed":
            token = "nonsense"
        else:
            token = await _token(
                db,
                user,
                revoked_at=now if kind == "revoked" else None,
                expires_at=now - timedelta(seconds=1) if kind == "expired" else None,
            )
        assert (await external_client.get("/api/hosts", headers=_bearer(token))).status_code == 401

    async def test_must_change_password_applies_to_tokens(self, db, external_client):
        token = await _token(db, await _user(db, "admin", must_change_password=True))
        resp = await external_client.get("/api/hosts", headers=_bearer(token))
        assert resp.status_code == 403
        assert resp.json()["detail"] == "password_change_required"

    async def test_use_is_recorded_at_most_once_a_minute(self, db, external_client, monkeypatch):
        from app.auth import api_tokens

        calls: list[int] = []

        async def fake_touch(token_id, now):
            calls.append(token_id)

        monkeypatch.setattr(api_tokens, "_touch", fake_touch)
        user = await _user(db)
        token = await _token(db, user)
        await external_client.get("/api/hosts", headers=_bearer(token))
        assert len(calls) == 1
        row = (await db.execute(select(ApiToken).where(ApiToken.user_id == user.id))).scalar_one()
        row.last_used_at = datetime.now(UTC)
        await db.flush()
        await external_client.get("/api/hosts", headers=_bearer(token))
        assert len(calls) == 1

    async def test_session_after_token_is_not_narrowed(self, app, db, external_client):
        """The test session shares one identity map; a cookie request must
        not inherit the token a previous request left on the user."""
        user = await _user(db, "operator")
        token = await _token(db, user, permissions=["hosts.view"])
        await external_client.get("/api/users/me", headers=_bearer(token))
        c = await _session_client(app, user)
        try:
            me = (await c.get("/api/users/me")).json()
            assert "sync.run" in me["permissions"]
        finally:
            await c.aclose()


class TestCsrf:
    async def test_bearer_post_without_cookies_skips_csrf(self, db, external_client):
        token = await _token(db, await _user(db, "operator"))
        resp = await external_client.post(
            "/api/sync/hosts/999999/bulk", headers=_bearer(token), json={}
        )
        assert resp.status_code != 403

    async def test_cookie_post_without_csrf_is_refused_even_with_bearer(self, app, db):
        user = await _user(db, "operator")
        token = await _token(db, user)
        c = await _session_client(app, user, csrf=False)
        try:
            for headers in ({}, _bearer("bogus"), _bearer(token)):
                resp = await c.post("/api/sync/hosts/999999/bulk", headers=headers, json={})
                assert resp.status_code == 403
                assert "CSRF" in resp.json()["detail"]
        finally:
            await c.aclose()


class TestManagement:
    async def test_create_list_use_revoke(self, app, db, external_client):
        user = await _user(db, "viewer")
        c = await _session_client(app, user)
        try:
            resp = await c.post("/api/users/me/tokens", json={"name": "ci", "expires_in_days": 30})
            assert resp.status_code == 201, resp.text
            created = resp.json()
            token = created["token"]
            assert token.startswith("unb_") and created["token_prefix"] == token[:12]
            assert created["expires_at"] is not None

            listed = (await c.get("/api/users/me/tokens")).json()
            assert [t["id"] for t in listed] == [created["id"]]
            assert "token" not in listed[0]

            hosts = await external_client.get("/api/hosts", headers=_bearer(token))
            assert hosts.status_code == 200

            assert (await c.delete(f"/api/users/me/tokens/{created['id']}")).status_code == 200
            hosts = await external_client.get("/api/hosts", headers=_bearer(token))
            assert hosts.status_code == 401
        finally:
            await c.aclose()

        row = await db.get(ApiToken, created["id"])
        assert len(row.token_hash) == 64 and row.token_hash == hash_token(token)
        for column in ("name", "token_prefix", "token_hash"):
            assert getattr(row, column) != token
        audits = (
            (await db.execute(select(AuditLog).where(AuditLog.entity_type == "api_token")))
            .scalars()
            .all()
        )
        assert {a.action for a in audits} == {"api_token_created", "api_token_revoked"}
        assert all(token not in repr(a.after_state) + repr(a.before_state) for a in audits)

    async def test_the_plaintext_is_never_logged(self, app, db, external_client, caplog):
        caplog.set_level("DEBUG")
        c = await _session_client(app, await _user(db, "operator"))
        try:
            token = (await c.post("/api/users/me/tokens", json={"name": "logs"})).json()["token"]
        finally:
            await c.aclose()
        assert (await external_client.get("/api/hosts", headers=_bearer(token))).status_code == 200
        assert caplog.records
        assert all(token not in r.getMessage() for r in caplog.records)

    async def test_a_token_cannot_reset_anyones_password(self, db, external_client):
        other = await _user(db, "viewer")
        token = await _token(db, await _user(db, "admin"))
        resp = await external_client.post(
            f"/api/admin/users/{other.id}/reset-password",
            headers=_bearer(token),
            json={"password": "AnotherPass1!-long"},
        )
        assert resp.status_code == 403
        assert resp.json()["detail"] == "token_cannot_manage_tokens"

    async def test_requested_permissions_must_be_held(self, app, db):
        c = await _session_client(app, await _user(db, "viewer"))
        try:
            resp = await c.post(
                "/api/users/me/tokens", json={"name": "x", "permissions": ["sync.run"]}
            )
            assert resp.status_code == 422
            resp = await c.post(
                "/api/users/me/tokens", json={"name": "x", "permissions": ["no.such"]}
            )
            assert resp.status_code == 422
            resp = await c.post(
                "/api/users/me/tokens", json={"name": "x", "permissions": ["hosts.view"]}
            )
            assert resp.status_code == 201
            assert resp.json()["permissions"] == ["hosts.view"]
        finally:
            await c.aclose()

    async def test_a_token_cannot_manage_tokens_or_the_account(self, db, external_client):
        user = await _user(db, "admin")
        token = await _token(db, user)
        h = _bearer(token)
        for method, path, body in (
            ("GET", "/api/users/me/tokens", None),
            ("POST", "/api/users/me/tokens", {"name": "child"}),
            ("DELETE", "/api/users/me/tokens/1", None),
            ("GET", f"/api/admin/users/{user.id}/tokens", None),
            ("DELETE", "/api/admin/tokens/1", None),
            (
                "PATCH",
                "/api/users/me",
                {"password": "AnotherPass1!-long", "current_password": PASSWORD},
            ),
            ("PATCH", f"/api/admin/users/{user.id}", {"email": "taken@example.com"}),
            (
                "POST",
                f"/api/admin/users/{user.id}/reset-password",
                {"password": "AnotherPass1!-long"},
            ),
        ):
            resp = await external_client.request(method, path, headers=h, json=body)
            assert resp.status_code == 403, (method, path, resp.text)
            assert resp.json()["detail"] == "token_cannot_manage_tokens"

    async def test_cannot_revoke_someone_elses_token_as_yourself(self, app, db):
        other = await _user(db, "viewer")
        await _token(db, other)
        row = (await db.execute(select(ApiToken).where(ApiToken.user_id == other.id))).scalar_one()
        c = await _session_client(app, await _user(db, "operator"))
        try:
            assert (await c.delete(f"/api/users/me/tokens/{row.id}")).status_code == 404
        finally:
            await c.aclose()

    async def test_admin_lists_and_revokes_anyones_tokens(self, app, db):
        other = await _user(db, "viewer")
        await _token(db, other)
        row = (await db.execute(select(ApiToken).where(ApiToken.user_id == other.id))).scalar_one()
        c = await _session_client(app, await _user(db, "admin"))
        try:
            listed = (await c.get(f"/api/admin/users/{other.id}/tokens")).json()
            assert [t["id"] for t in listed] == [row.id]
            resp = await c.delete(f"/api/admin/tokens/{row.id}")
            assert resp.status_code == 200 and resp.json()["revoked_at"]
        finally:
            await c.aclose()

    async def test_viewer_cannot_use_admin_routes(self, app, db):
        c = await _session_client(app, await _user(db, "viewer"))
        try:
            assert (await c.get("/api/admin/users/1/tokens")).status_code == 403
        finally:
            await c.aclose()

    async def test_deleting_the_user_deletes_their_tokens(self, db):
        user = await _user(db)
        await _token(db, user)
        await db.delete(user)
        await db.flush()
        left = (await db.execute(select(ApiToken).where(ApiToken.user_id == user.id))).all()
        assert left == []
