"""The secret provider seam (S-004): every stored credential goes through
``app.crypto.secrets``, and an extension can answer for one."""

from __future__ import annotations

import ast
from pathlib import Path

import asyncssh
import pytest

from app.ai.models import AIProvider
from app.crypto.encryption import encrypt_ssh_key
from app.crypto.key_management import get_master_key
from app.crypto.secrets import (
    SecretRef,
    SecretUnavailable,
    register_secret_provider,
    reset_secret_providers,
    reveal,
    reveal_sync,
    store,
)
from app.grafana.models import GrafanaInstance
from app.models.git_repository import GitRepository
from app.models.ssh_key import SSHKey
from app.notifications.models import SMTPSettings
from app.proxmox.models import ProxmoxNode

APP = Path(__file__).resolve().parents[1] / "app"

COLUMNS = [
    (SSHKey, "encrypted_private_key"),
    (ProxmoxNode, "encrypted_token_secret"),
    (GitRepository, "encrypted_https_token"),
    (GitRepository, "encrypted_webhook_secret"),
    (GrafanaInstance, "encrypted_token"),
    (AIProvider, "encrypted_api_key"),
    (SMTPSettings, "encrypted_password"),
]


@pytest.fixture(autouse=True)
def _no_providers():
    reset_secret_providers()
    yield
    reset_secret_providers()


class FakeProvider:
    name = "fake"

    def __init__(self, answers: dict[SecretRef, str] | None = None, fail: bool = False):
        self.answers = answers or {}
        self.asked: list[tuple[SecretRef, bytes | None]] = []
        self.fail = fail

    def resolve(self, ref, stored):
        self.asked.append((ref, stored))
        if self.fail:
            raise SecretUnavailable(ref, "vault sealed")
        return self.answers.get(ref)


def _pem() -> str:
    return asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode()


class TestDefaultPath:
    @pytest.mark.parametrize(("model", "column"), COLUMNS)
    async def test_each_column_round_trips(self, model, column):
        row = model(id=7)
        store(row, column, "s3cret")
        assert getattr(row, column) != b"s3cret"
        assert reveal_sync(row, column) == "s3cret"
        assert await reveal(row, column) == "s3cret"

    async def test_a_blob_written_before_the_seam_still_reads(self):
        row = SSHKey(id=1, encrypted_private_key=encrypt_ssh_key("old", get_master_key()))
        assert await reveal(row, "encrypted_private_key") == "old"

    async def test_empty_columns(self):
        row = GrafanaInstance(id=1)
        store(row, "encrypted_token", "")
        assert row.encrypted_token is None
        assert await reveal(row, "encrypted_token") is None
        key = SSHKey(id=1)
        store(key, "encrypted_private_key", None)
        assert key.encrypted_private_key is None

    def test_a_row_without_an_id_cannot_be_named(self):
        with pytest.raises(ValueError, match="no id"):
            SecretRef.of(SSHKey(), "encrypted_private_key")


class TestProviders:
    async def test_a_provider_is_asked_and_its_answer_wins(self):
        row = ProxmoxNode(id=3, encrypted_token_secret=b"not a ciphertext")
        ref = SecretRef("proxmox_nodes", 3, "encrypted_token_secret")
        provider = FakeProvider({ref: "from-vault"})
        register_secret_provider(provider)
        assert await reveal(row, "encrypted_token_secret") == "from-vault"
        assert reveal_sync(row, "encrypted_token_secret") == "from-vault"
        assert provider.asked == [(ref, b"not a ciphertext")] * 2

    async def test_none_falls_through_to_the_next_and_the_default(self):
        first, second = FakeProvider(), FakeProvider()
        register_secret_provider(first)
        register_secret_provider(second)
        register_secret_provider(first)  # a repeat is ignored
        row = AIProvider(id=9)
        store(row, "encrypted_api_key", "sk-default")
        assert await reveal(row, "encrypted_api_key") == "sk-default"
        assert len(first.asked) == 1 and len(second.asked) == 1

    async def test_unavailable_is_raised_not_papered_over(self):
        register_secret_provider(FakeProvider(fail=True))
        row = SSHKey(id=1)
        store(row, "encrypted_private_key", "stored")
        with pytest.raises(SecretUnavailable, match="vault sealed"):
            await reveal(row, "encrypted_private_key")
        with pytest.raises(SecretUnavailable):
            reveal_sync(row, "encrypted_private_key")


@pytest.mark.integration
class TestCallSites:
    async def _host_with_garbage_key(self, db):
        from tests.conftest import create_host

        key = SSHKey(name="seam", encrypted_private_key=b"garbage-not-decryptable", ssh_user="root")
        db.add(key)
        await db.flush()
        host = await create_host(db, ssh_key_id=key.id)
        return host, key

    async def test_load_host_key_uses_the_provider(self, db):
        from app.ssh_utils import load_host_key

        host, key = await self._host_with_garbage_key(db)
        pem = _pem()
        provider = FakeProvider({SecretRef.of(key, "encrypted_private_key"): pem})
        register_secret_provider(provider)
        loaded = await load_host_key(db, host)
        assert loaded is not None
        assert loaded.export_public_key() == asyncssh.import_private_key(pem).export_public_key()

    async def test_the_drift_sweep_reads_through_the_provider(self, db):
        from app.tasks.drift_sweep import load_private_key_pem

        host, key = await self._host_with_garbage_key(db)
        register_secret_provider(FakeProvider({SecretRef.of(key, "encrypted_private_key"): "PEM"}))
        assert await load_private_key_pem(host, db) == "PEM"

    async def test_an_unavailable_key_fails_the_task_path(self, db):
        from app.tasks.drift_sweep import load_private_key_pem

        host, _key = await self._host_with_garbage_key(db)
        register_secret_provider(FakeProvider(fail=True))
        with pytest.raises(SecretUnavailable):
            await load_private_key_pem(host, db)


def test_no_direct_cipher_calls_outside_app_crypto():
    """Every credential read or write goes through app.crypto.secrets."""
    offenders = []
    for path in APP.rglob("*.py"):
        if path.is_relative_to(APP / "crypto"):
            continue
        tree = ast.parse(path.read_text(), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
                if name in ("encrypt_ssh_key", "decrypt_ssh_key"):
                    offenders.append(f"{path.relative_to(APP.parent)}:{node.lineno}")
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and node.module.startswith("app.crypto")
            ):
                for alias in node.names:
                    if alias.name in ("encrypt_ssh_key", "decrypt_ssh_key"):
                        offenders.append(f"{path.relative_to(APP.parent)}:{node.lineno} (import)")
    assert not offenders, "use app.crypto.secrets instead:\n" + "\n".join(offenders)
