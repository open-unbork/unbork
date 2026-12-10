"""The snapshot provider interface (S-003).

A provider other than Proxmox serves a host that has no Proxmox mapping,
end to end through both executors; with no provider resolving a host the
run says what it always said; and nothing in the task or assistant code
reaches the Proxmox API around the interface.
"""

from __future__ import annotations

import ast
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import select

from app.models.action_run import ActionHostRun, ActionRun
from app.snapshots import (
    Capabilities,
    SnapshotHandle,
    SnapshotInfo,
    VMRef,
    provider_for,
    providers,
    register_snapshot_provider,
    unregister_snapshot_provider,
)
from tests.conftest import create_group, create_host, create_ssh_key
from tests.snapshot_capable import refuse_on_unsnapshottable, warn_on_unsnapshottable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sample_pack")]


class FakeProvider:
    """A provider that serves the hosts it is told about, with no Proxmox."""

    kind = "fake"

    def __init__(self, host_ids: set[int]) -> None:
        self.host_ids = host_ids
        self.created: list[tuple[int, str]] = []
        self.rolled_back: list[str] = []
        self.deleted: list[str] = []

    async def resolve(self, db, host_id):  # noqa: ARG002
        if host_id not in self.host_ids:
            return None
        return VMRef(kind=self.kind, host_id=host_id, ref={"id": host_id}, label=f"fake/{host_id}")

    async def capabilities(self, vm, *, min_free_bytes=0):  # noqa: ARG002
        return Capabilities(can_snapshot=True)

    async def create(
        self,
        vm,
        *,
        label,  # noqa: ARG002
        run_id,
        name_prefix,
        include_ram=False,
        lock_wait_seconds=0,  # noqa: ARG002
        on_wait=None,  # noqa: ARG002
    ):
        name = f"{name_prefix}-{run_id}-{len(self.created)}"
        self.created.append((vm.host_id, name))
        return SnapshotHandle(
            kind=self.kind, host_id=vm.host_id, name=name, ref=vm.ref, include_ram=include_ram
        )

    async def rollback(self, handle, *, start=True):  # noqa: ARG002
        self.rolled_back.append(handle.name)

    async def delete(self, handle, *, lock_wait_seconds=None):  # noqa: ARG002
        self.deleted.append(handle.name)

    async def list(self, vm):  # noqa: ARG002
        return [SnapshotInfo(name=n) for _h, n in self.created]

    async def status(self, vm):  # noqa: ARG002
        return "running"

    def handle_for(self, vm, name, *, include_ram=False):
        return SnapshotHandle(
            kind=self.kind, host_id=vm.host_id, name=name, ref=vm.ref, include_ram=include_ram
        )


class _FakeRedis:
    def exists(self, *_a):
        return 0

    def publish(self, *_a):
        return None

    def setex(self, *_a, **_kw):
        return None


@pytest.fixture(autouse=True)
def patch_task_session(db):
    @asynccontextmanager
    async def _fake():
        yield db

    with patch("app.db.task_session", new=_fake):
        yield


@pytest.fixture(autouse=True)
def quiet_side_effects():
    async def _ok(*_a, **_kw):
        return True, None

    async def _verify(*_a, **_kw):
        return {"passed": True, "services_ok": True, "packages_ok": True}

    async def _recovered(host, ssh_key_path, db, **_kw):  # noqa: ARG001
        return {"success": True}

    with (
        patch("redis.from_url", return_value=_FakeRedis()),
        patch("app.tasks.action_host._preflight_reachable", side_effect=_ok),
        patch("app.workflows.steps.verify.run_verification", side_effect=_verify),
        patch("app.snapshots.recover.wait_for_host", side_effect=_recovered),
    ):
        yield


@pytest.fixture
def fake_provider():
    provider = FakeProvider(set())
    register_snapshot_provider(provider)
    yield provider
    unregister_snapshot_provider(provider)


def _runner(status="successful", rc=0, events=None):
    runner = MagicMock()
    runner.stdout = "PLAY RECAP\n"
    runner.status = status
    runner.rc = rc
    runner.events = events or []
    return runner


class TestTheRegistry:
    def test_proxmox_is_first(self):
        assert providers()[0].kind == "proxmox"

    def test_registering_twice_is_a_no_op(self, fake_provider):
        register_snapshot_provider(fake_provider)
        assert sum(1 for p in providers() if p is fake_provider) == 1

    def test_a_non_provider_is_refused(self):
        with pytest.raises(TypeError):
            register_snapshot_provider(object())

    async def test_no_provider_resolves_an_unmapped_host(self, db):
        host = await create_host(db)
        assert await provider_for(db, host.id) is None

    async def test_a_later_provider_serves_what_proxmox_does_not(self, db, fake_provider):
        host = await create_host(db)
        fake_provider.host_ids.add(host.id)
        provider, vm = await provider_for(db, host.id)
        assert provider is fake_provider
        assert vm.label == f"fake/{host.id}"


class TestTheHostExecutor:
    async def _run(self, db, *, succeed: bool):
        key = await create_ssh_key(db)
        host = await create_host(db, ssh_key_id=key.id, hostname="fake-provider-host")
        run = ActionRun(
            action_key="linux-upgrade",
            action_version="1.0",
            host_id=host.id,
            parameters={},
            parallelism=1,
            status="queued",
        )
        db.add(run)
        await db.flush()
        hr = ActionHostRun(action_run_id=run.id, host_id=host.id, status="queued")
        db.add(hr)
        await db.commit()

        from app.tasks.action_host import _run_action_host_async

        runner = _runner() if succeed else _runner("failed", 2)
        with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
            await _run_action_host_async(run.id, hr.id)
        return host, (
            await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr.id))
        ).scalar_one()

    async def test_a_failed_run_snapshots_rolls_back_and_deletes(self, db, fake_provider):
        fake_provider.host_ids = _AnyHost()
        _host, hr = await self._run(db, succeed=False)

        assert len(fake_provider.created) == 1
        name = fake_provider.created[0][1]
        assert hr.snapshot_name == name
        assert fake_provider.rolled_back == [name]
        assert fake_provider.deleted == [name]
        assert f"[snapshot] created {name} on fake/" in hr.output
        assert f"[cleanup] snapshot {name} deleted after rollback" in hr.output

    async def test_with_no_provider_the_run_is_refused(self, db):
        with refuse_on_unsnapshottable():
            _host, hr = await self._run(db, succeed=True)
        assert hr.status == "failed"
        assert "[snapshot] not possible: host has no VM mapping" in (hr.output or "")
        assert hr.snapshot_name is None

    async def test_with_no_provider_and_warn_the_old_line_is_logged(self, db):
        with warn_on_unsnapshottable():
            _host, hr = await self._run(db, succeed=True)
        assert "no Proxmox VM mapping" in (hr.output or "")
        assert hr.snapshot_name is None


class TestTheGroupExecutor:
    async def test_a_failed_member_is_rolled_back_through_the_provider(self, db, fake_provider):
        key = await create_ssh_key(db)
        group = await create_group(db)
        ok = await create_host(db, hostname="fp-ok", ssh_key_id=key.id, group_ids=[group.id])
        bad = await create_host(db, hostname="fp-bad", ssh_key_id=key.id, group_ids=[group.id])
        fake_provider.host_ids = {ok.id, bad.id}
        run = ActionRun(
            action_key="k8s-upgrade",
            action_version="1.0",
            group_id=group.id,
            parameters={"target_version": "1.30.4"},
            parallelism=1,
            status="queued",
        )
        db.add(run)
        await db.commit()

        runner = _runner(
            "failed",
            2,
            [
                {"event": "runner_on_ok", "event_data": {"host": "fp-ok"}},
                {"event": "runner_on_failed", "event_data": {"host": "fp-bad", "res": {}}},
            ],
        )
        from app.tasks.action_group import _run_action_group_async

        with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
            await _run_action_group_async(run.id)

        names = dict(fake_provider.created)
        assert set(names) == {ok.id, bad.id}
        assert fake_provider.rolled_back == [names[bad.id]]
        assert sorted(fake_provider.deleted) == sorted(names.values())


class _AnyHost:
    """A host-id set that holds every host."""

    def __contains__(self, _item):
        return True


# ---------------------------------------------------------------------------
# Guard: the Proxmox API is reached only through app.snapshots
# ---------------------------------------------------------------------------

_APP = Path(__file__).resolve().parents[1] / "app"
_SNAPSHOT_METHODS = {"create_snapshot", "rollback_snapshot", "delete_snapshot", "list_snapshots"}


def _guarded_files():
    for sub in ("tasks", "ai"):
        yield from sorted((_APP / sub).rglob("*.py"))


@pytest.mark.parametrize("path", list(_guarded_files()), ids=lambda p: str(p.relative_to(_APP)))
def test_no_task_or_assistant_module_reaches_proxmox_around_the_interface(path: Path):
    """``app/tasks`` and ``app/ai`` never import ``ProxmoxClient`` or call a
    snapshot method on a client themselves. ``app/proxmox`` and
    ``app/api/proxmox_*.py`` manage connections and are out of scope."""
    tree = ast.parse(path.read_text(), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "ProxmoxClient" for a in node.names):
            found.append(f"line {node.lineno}: imports ProxmoxClient")
        elif isinstance(node, ast.Attribute) and node.attr == "ProxmoxClient":
            found.append(f"line {node.lineno}: uses ProxmoxClient")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in _SNAPSHOT_METHODS
            and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "provider")
        ):
            found.append(f"line {node.lineno}: calls .{node.func.attr}()")
    assert not found, f"{path.relative_to(_APP)} goes around app.snapshots: {found}"
