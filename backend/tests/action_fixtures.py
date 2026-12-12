"""Fixtures and helpers shared by the action executor tests.

Moved out of ``test_action_host.py`` (C-069): several test modules used
them, and importing one test module from another also collected its
tests' names into the importer. ``patch_task_session`` and
``bypass_preflight`` are autouse wherever they are imported.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import MagicMock, patch

import pytest

from app.models.action_run import ActionHostRun, ActionRun
from tests.conftest import create_host, create_ssh_key
from tests.snapshot_capable import SnapshotCapable

# ---------------------------------------------------------------------------
# Common stubs
# ---------------------------------------------------------------------------


class _FakeRedis:
    def __init__(self):
        self.published: list[tuple[str, str]] = []

    def exists(self, *_args):
        return 0  # never cancelled

    def publish(self, channel, payload):
        self.published.append((channel, payload))
        return None

    def setex(self, *_args, **_kwargs):
        return None


@pytest.fixture(autouse=True)
def patch_task_session(db):
    """Make the action_host task's ``task_session()`` yield the test session."""

    @asynccontextmanager
    async def _fake():
        yield db

    with patch("app.db.task_session", new=_fake):
        yield


@pytest.fixture
def fake_redis():
    fr = _FakeRedis()
    with patch("redis.from_url", return_value=fr):
        yield fr


@pytest.fixture(autouse=True)
def bypass_preflight():
    """The per-host executor now SSH-probes the host before running the
    playbook. The envelope/toggle tests use fake hosts that aren't
    reachable, so default the probe to success. The dedicated preflight
    tests below patch it themselves to exercise the failure path."""

    async def _ok(_host_id, _ssh_key_path):
        return True, None

    with patch("app.tasks.action_host._preflight_reachable", side_effect=_ok):
        yield


class _FakeProxmoxClient(SnapshotCapable):
    """In-memory stand-in for ProxmoxClient, recording what was called."""

    def __init__(self) -> None:
        self.created: list[tuple[str, int, str]] = []
        self.rolled_back: list[tuple[str, int, str]] = []
        self.deleted: list[tuple[str, int, str]] = []
        self.started: list[tuple[str, int]] = []

    async def create_snapshot(self, pve_node, vmid, name, description="", *, vm_type="qemu"):  # noqa: ARG002
        self.created.append((pve_node, vmid, name))
        return f"UPID:{pve_node}:{vmid}:{name}"

    async def rollback_snapshot(self, pve_node, vmid, name, *, vm_type="qemu"):  # noqa: ARG002
        self.rolled_back.append((pve_node, vmid, name))
        return f"UPID:{pve_node}:{vmid}:rb:{name}"

    async def delete_snapshot(self, pve_node, vmid, name, *, vm_type="qemu"):  # noqa: ARG002
        self.deleted.append((pve_node, vmid, name))
        return f"UPID:{pve_node}:{vmid}:rm:{name}"

    async def start_vm(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        self.started.append((pve_node, vmid))
        return f"UPID:{pve_node}:{vmid}:start"

    async def wait_for_task(self, *args, **kwargs):  # noqa: ARG002
        return None


@pytest.fixture
def fake_proxmox():
    """Patch ProxmoxClient + short-circuit the rollback's SSH-recovery
    poll so tests don't sleep. Yields the in-memory stub so assertions
    can inspect what was called."""
    client = _FakeProxmoxClient()

    async def _fake_rollback(
        proxmox_client,
        pve_node,
        vmid,
        snapshot_name,
        host,
        ssh_key_path,
        db,  # noqa: ARG001
        *,
        vm_type="qemu",  # noqa: ARG001
    ):
        await proxmox_client.rollback_snapshot(pve_node, vmid, snapshot_name)
        await proxmox_client.start_vm(pve_node, vmid)
        return {"success": True}

    with (
        patch("app.proxmox.client.ProxmoxClient", return_value=client),
        patch("app.workflows.steps.rollback.rollback_to_snapshot", side_effect=_fake_rollback),
    ):
        yield client


@pytest.fixture
def fake_verify_pass():
    """Default-pass for the built-in verify helper. Tests that want to
    exercise the verify-skipped path can leave this in place — the
    helper just never gets called when ``verify_enabled=False``."""

    async def _ok(*args, **kwargs):  # noqa: ARG001
        return {"passed": True, "services_ok": True, "packages_ok": True}

    with patch("app.workflows.steps.verify.run_verification", side_effect=_ok):
        yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _runner_mixed(succeeded: list[str], failed: list[str]):
    """Build a runner stub where ``failed`` hosts emit ``runner_on_failed``."""
    runner = MagicMock()
    runner.stdout = "PLAY RECAP"
    runner.status = "failed" if failed else "successful"
    runner.rc = 2 if failed else 0
    events: list[dict] = []
    for h in succeeded:
        events.append({"event": "runner_on_ok", "event_data": {"host": h}})
    for h in failed:
        events.append(
            {
                "event": "runner_on_failed",
                "event_data": {"host": h, "res": {"msg": f"{h} task failed"}},
            }
        )
    runner.events = events
    return runner


async def _seed_proxmox_node(db) -> int:
    from app.crypto.encryption import encrypt_ssh_key
    from app.crypto.key_management import get_master_key
    from app.proxmox.models import ProxmoxNode

    node = ProxmoxNode(
        name=f"pve-{id(db)}",
        api_url="https://pve.test:8006",
        token_id="unbork@pve!ci",
        encrypted_token_secret=encrypt_ssh_key("token-secret", get_master_key()),
        verify_ssl=False,
    )
    db.add(node)
    await db.flush()
    return node.id


async def _seed_vm_mapping(db, host_id: int, proxmox_node_id: int, vmid: int) -> None:
    from app.proxmox.vm_mapping import VMMapping

    mapping = VMMapping(
        host_id=host_id,
        proxmox_node_id=proxmox_node_id,
        pve_node_name="pve1",
        vmid=vmid,
        vm_name=f"vm-{vmid}",
    )
    db.add(mapping)
    await db.flush()


def _runner(*, status: str = "successful", rc: int = 0):
    runner = MagicMock()
    runner.stdout = "PLAY RECAP\n"
    runner.status = status
    runner.rc = rc
    runner.events = []
    return runner


async def _make_destructive_run(
    db,
    *,
    snapshot_enabled: bool = True,
    verify_enabled: bool = True,
    auto_rollback: bool = True,
):
    """Create a destructive host-targeted ActionRun with a Proxmox VM
    mapping, returning ``(run_id, host_run_id, host_id, proxmox_node_id)``."""
    key = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=key.id, hostname="envelope-host")
    pve_id = await _seed_proxmox_node(db)
    await _seed_vm_mapping(db, host.id, pve_id, vmid=801)
    await db.flush()

    # ``linux-upgrade`` is the sample pack's destructive action with
    # ``supports_host: true``. Use it so the orchestrator's per-host
    # path actually executes the envelope.
    run = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0",
        host_id=host.id,
        parameters={},
        parallelism=1,
        status="queued",
        snapshot_enabled=snapshot_enabled,
        verify_enabled=verify_enabled,
        auto_rollback=auto_rollback,
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(action_run_id=run.id, host_id=host.id, status="queued")
    db.add(hr)
    await db.flush()
    await db.commit()
    return run.id, hr.id, host.id, pve_id


# ---------------------------------------------------------------------------
# Toggle: snapshot_enabled
# ---------------------------------------------------------------------------


async def _make_simple_run(db):
    """A non-destructive host-targeted run using a sample-pack action, so the
    executor reaches the preflight step without needing a Proxmox mapping."""
    key = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=key.id, hostname="preflight-host")
    run = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0",
        host_id=host.id,
        parameters={},
        parallelism=1,
        status="queued",
        snapshot_enabled=False,
        verify_enabled=False,
        auto_rollback=False,
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(action_run_id=run.id, host_id=host.id, status="queued")
    db.add(hr)
    await db.flush()
    await db.commit()
    return run.id, hr.id
