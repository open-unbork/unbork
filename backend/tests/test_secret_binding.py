"""Stored secrets are bound to their row and column (C-060, SEC-50)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy import select, text

from app.crypto import secrets as secrets_mod
from app.crypto.encryption import encrypt_ssh_key
from app.crypto.key_management import get_master_key
from app.crypto.secrets import reveal, reveal_sync, store
from app.grafana.models import GrafanaInstance
from app.models.git_repository import GitAuthType, GitRepository
from app.models.ssh_key import SSHKey
from app.notifications.models import SMTPSettings
from app.proxmox.models import ProxmoxNode
from tests.conftest import create_ssh_key

pytestmark = pytest.mark.integration

MIGRATION = (
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0073_bind_secrets_to_rows.py"
)


def _migration():
    spec = importlib.util.spec_from_file_location("m0073", MIGRATION)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def no_fallback(monkeypatch):
    monkeypatch.setattr(secrets_mod, "ALLOW_UNBOUND_FALLBACK", False)


async def _repo(db, name="bind") -> GitRepository:
    repo = GitRepository(
        name=name, url=f"https://example.com/{name}.git", branch="main", auth_type=GitAuthType.none
    )
    db.add(repo)
    await db.flush()
    return repo


class TestCopiesDoNotDecrypt:
    async def test_a_key_copied_to_another_row(self, db, caplog):
        a = await create_ssh_key(db)
        b = await create_ssh_key(db)
        b_id = b.id
        await db.execute(
            text(
                "UPDATE ssh_keys SET encrypted_private_key = "
                "(SELECT encrypted_private_key FROM ssh_keys WHERE id = :a) WHERE id = :b"
            ),
            {"a": a.id, "b": b.id},
        )
        db.expire_all()
        b = (await db.execute(select(SSHKey).where(SSHKey.id == b_id))).scalar_one()
        with pytest.raises(InvalidTag):
            await reveal(b, "encrypted_private_key")
        assert f"ssh_keys.encrypted_private_key of row {b_id}" in caplog.text

    async def test_a_token_copied_to_another_column_of_the_same_row(self, db):
        repo = await _repo(db)
        store(repo, "encrypted_https_token", "ghp_token")
        repo.encrypted_webhook_secret = repo.encrypted_https_token
        assert reveal_sync(repo, "encrypted_https_token") == "ghp_token"
        with pytest.raises(InvalidTag):
            reveal_sync(repo, "encrypted_webhook_secret")


class TestUnboundBlobs:
    def test_read_with_the_fallback_and_refused_without(self, monkeypatch, caplog):
        row = SSHKey(id=5, encrypted_private_key=encrypt_ssh_key("old", get_master_key()))
        assert reveal_sync(row, "encrypted_private_key") == "old"
        assert "not bound to its row" in caplog.text
        monkeypatch.setattr(secrets_mod, "ALLOW_UNBOUND_FALLBACK", False)
        with pytest.raises(InvalidTag):
            reveal_sync(row, "encrypted_private_key")

    def test_store_needs_an_id(self):
        with pytest.raises(ValueError, match="no id"):
            store(SSHKey(), "encrypted_private_key", "pem")


class TestMigration:
    async def _seed_old_form(self, db):
        key = get_master_key()
        ssh = SSHKey(name="old-ssh", encrypted_private_key=encrypt_ssh_key("pem", key))
        node = ProxmoxNode(
            name="old-pve",
            api_url="https://pve.example:8006",
            token_id="u@pam!t",
            encrypted_token_secret=encrypt_ssh_key("pve-secret", key),
        )
        repo = GitRepository(
            name="old-git",
            url="https://example.com/old.git",
            branch="main",
            auth_type=GitAuthType.https_token,
            encrypted_https_token=encrypt_ssh_key("ghp", key),
            encrypted_webhook_secret=encrypt_ssh_key("hook", key),
        )
        graf = GrafanaInstance(
            name="old-graf",
            kind="mimir",
            url="https://mimir.example",
            auth_type="bearer",
            encrypted_token=encrypt_ssh_key("graf", key),
        )
        smtp = SMTPSettings(id=1, encrypted_password=encrypt_ssh_key("mail", key))
        db.add_all([ssh, node, repo, graf, smtp])
        await db.flush()
        return [
            (ssh, "encrypted_private_key", "pem"),
            (node, "encrypted_token_secret", "pve-secret"),
            (repo, "encrypted_https_token", "ghp"),
            (repo, "encrypted_webhook_secret", "hook"),
            (graf, "encrypted_token", "graf"),
            (smtp, "encrypted_password", "mail"),
        ]

    async def _run(self, db, fn):
        conn = await db.connection()
        result = await conn.run_sync(lambda sync_conn: fn(sync_conn, get_master_key()))
        db.expire_all()
        return result

    async def test_bind_then_unbind(self, db, monkeypatch):
        m = _migration()
        seeded = await self._seed_old_form(db)
        counts = await self._run(db, m.bind_all)
        for row, column, _plain in seeded:
            assert counts[f"{row.__tablename__}.{column}"] >= 1

        monkeypatch.setattr(secrets_mod, "ALLOW_UNBOUND_FALLBACK", False)
        for row, column, plain in seeded:
            await db.refresh(row)
            assert await reveal(row, column) == plain

        again = await self._run(db, m.bind_all)
        assert set(again.values()) == {0}

        await self._run(db, m.unbind_all)
        key = get_master_key()
        from app.crypto.encryption import decrypt_ssh_key

        for row, column, plain in seeded:
            await db.refresh(row)
            assert decrypt_ssh_key(getattr(row, column), key) == plain

    async def test_a_blob_under_another_key_stops_it_without_writes(self, db):
        m = _migration()
        ssh = SSHKey(name="alien", encrypted_private_key=encrypt_ssh_key("pem", b"\x01" * 32))
        db.add(ssh)
        await db.flush()
        before = ssh.encrypted_private_key
        with pytest.raises(RuntimeError, match="decrypts neither"):
            await self._run(db, m.bind_all)
        await db.refresh(ssh)
        assert ssh.encrypted_private_key == before


class TestCreatePathsBind:
    async def test_every_create_route_reads_back_without_the_fallback(
        self, db, superuser_client, no_fallback
    ):
        c = superuser_client
        pem = "-----BEGIN OPENSSH PRIVATE KEY-----\nx\n-----END OPENSSH PRIVATE KEY-----\n"
        r = await c.post("/api/ssh-keys", json={"name": "bind-key", "private_key": pem})
        assert r.status_code in (200, 201), r.text
        key = await db.get(SSHKey, r.json()["id"])
        assert await reveal(key, "encrypted_private_key") == pem

        r = await c.post(
            "/api/proxmox/nodes",
            json={
                "name": "bind-pve",
                "api_url": "https://pve.example:8006",
                "token_id": "u@pam!t",
                "token_secret": "pve-secret",
            },
        )
        assert r.status_code == 201, r.text
        node = await db.get(ProxmoxNode, r.json()["id"])
        assert await reveal(node, "encrypted_token_secret") == "pve-secret"

        r = await c.post(
            "/api/grafana/instances",
            json={
                "name": "bind-graf",
                "kind": "mimir",
                "url": "https://mimir.example",
                "auth_type": "bearer",
                "token": "graf",
            },
        )
        assert r.status_code in (200, 201), r.text
        graf = await db.get(GrafanaInstance, r.json()["id"])
        assert await reveal(graf, "encrypted_token") == "graf"

        r = await c.post(
            "/api/git-repos",
            json={
                "name": "bind-git",
                "url": "https://example.com/bind.git",
                "branch": "main",
                "https_token": "ghp",
                "webhook_secret": "hook",
            },
        )
        assert r.status_code == 201, r.text
        repo = await db.get(GitRepository, r.json()["id"])
        assert await reveal(repo, "encrypted_https_token") == "ghp"
        assert await reveal(repo, "encrypted_webhook_secret") == "hook"

        r = await c.put(
            "/api/notifications/email",
            json={"host": "smtp.example", "from_address": "u@example.com", "password": "mail"},
        )
        assert r.status_code == 200, r.text
        smtp = (await db.execute(select(SMTPSettings))).scalar_one()
        assert await reveal(smtp, "encrypted_password") == "mail"
