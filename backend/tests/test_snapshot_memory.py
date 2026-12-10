# ruff: noqa: F811 - the fixtures imported from tests.action_fixtures are requested by name
"""C-044: the snapshot before a destructive run can hold the VM's memory.

The client's request body, the snapshot step's timeout, the provider's
memory capability and its disk-only fallback, the rollback that starts a
guest only when it is not running, and the run log of both executors.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.proxmox.client import ProxmoxClient
from app.snapshots import precheck
from app.snapshots.proxmox import PROXMOX, vm_ref
from app.workflows.steps import rollback as rollback_step
from app.workflows.steps import snapshot as snapshot_step
from tests.action_fixtures import (
    bypass_preflight,  # noqa: F401
    fake_redis,  # noqa: F401
    patch_task_session,  # noqa: F401
)

GB = 1024**3


def _client() -> ProxmoxClient:
    return ProxmoxClient(
        api_url="https://pve.test:8006", token_id="t@pve!x", token_secret="s", verify_ssl=False
    )


class TestTheRequest:
    async def test_default_body_is_unchanged(self):
        client = _client()
        client._request = AsyncMock(return_value="UPID:1")
        await client.create_snapshot("pve1", 100, "snap", "desc")
        client._request.assert_awaited_once_with(
            "POST",
            "/api2/json/nodes/pve1/qemu/100/snapshot",
            json={"snapname": "snap", "description": "desc"},
        )

    async def test_vmstate_is_sent_for_a_vm(self):
        client = _client()
        client._request = AsyncMock(return_value="UPID:1")
        await client.create_snapshot("pve1", 100, "snap", "desc", vmstate=True)
        assert client._request.await_args.kwargs["json"] == {
            "snapname": "snap",
            "description": "desc",
            "vmstate": 1,
        }

    async def test_a_container_never_sends_vmstate(self):
        client = _client()
        client._request = AsyncMock(return_value="UPID:1")
        await client.create_snapshot("pve1", 100, "snap", "desc", vm_type="lxc", vmstate=True)
        assert client._request.await_args.args[1] == "/api2/json/nodes/pve1/lxc/100/snapshot"
        assert "vmstate" not in client._request.await_args.kwargs["json"]


class _Pve:
    """Records the snapshot calls and answers the reads."""

    def __init__(self, *, status="running", config=None, avail=100 * GB):
        self.status = status
        self.config = (
            {"scsi0": "local-lvm:vm-100-disk-0,size=32G", "memory": "4096"}
            if config is None
            else config
        )
        self.avail = avail
        self.created: list[dict] = []
        self.waits: list[dict] = []
        self.started = 0

    async def get_vm_config(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        return self.config

    async def list_node_storage(self, pve_node):  # noqa: ARG002
        return [
            {"storage": "local-lvm", "type": "lvmthin", "avail": self.avail},
            {"storage": "state", "type": "lvmthin", "avail": 1 * GB},
        ]

    async def get_vm_status(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        return {"status": self.status}

    async def create_snapshot(self, pve_node, vmid, name, description="", **kwargs):  # noqa: ARG002
        self.created.append({"description": description, **kwargs})
        return "UPID:snap"

    async def wait_for_task(self, pve_node, upid, **kwargs):  # noqa: ARG002
        self.waits.append(kwargs)

    async def rollback_snapshot(self, pve_node, vmid, name, *, vm_type="qemu"):  # noqa: ARG002
        return "UPID:rb"

    async def start_vm(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        self.started += 1
        return "UPID:start"


def _vm(client, vm_type="qemu"):
    return vm_ref(1, client=client, pve_node="pve1", vmid=100, vm_type=vm_type, node_name="lab")


async def _create(client, *, include_ram=True, vm_type="qemu", timeout_minutes=15):
    notes: list[str] = []
    with (
        patch.object(precheck, "min_free_bytes", return_value=2 * GB),
        patch("app.snapshots.proxmox.memory_timeout_seconds", return_value=timeout_minutes * 60),
    ):
        handle = await PROXMOX.create(
            _vm(client, vm_type),
            label="example",
            run_id=7,
            include_ram=include_ram,
            on_wait=notes.append,
        )
    return handle, notes


class TestCapabilitiesFromThePrecheck:
    async def test_a_guest_stopped_since_the_precheck_is_snapshotted_without_memory(self):
        client = _Pve()
        caps = await PROXMOX.capabilities(_vm(client))
        assert caps.can_include_ram
        client.status = "stopped"
        notes: list[str] = []
        handle = await PROXMOX.create(
            _vm(client),
            label="example",
            run_id=7,
            include_ram=True,
            on_wait=notes.append,
            capabilities=caps,
        )
        assert not handle.include_ram
        assert "vmstate" not in client.created[0]
        assert notes == ["memory not included: VM 100 is not running"]


class TestTheSnapshot:
    async def test_with_memory(self):
        client = _Pve()
        handle, notes = await _create(client, timeout_minutes=20)
        assert handle.include_ram
        assert notes == []
        assert client.created[0]["vmstate"] is True
        assert client.created[0]["description"].endswith(" with memory")
        assert client.waits == [{"timeout": 1200}]

    async def test_setting_off_is_todays_request(self):
        client = _Pve()
        handle, notes = await _create(client, include_ram=False)
        assert not handle.include_ram
        assert notes == []
        assert "vmstate" not in client.created[0]
        assert not client.created[0]["description"].endswith("with memory")
        assert client.waits == [{}]

    @pytest.mark.parametrize(
        ("client", "vm_type", "reason"),
        [
            (_Pve(), "lxc", "a container has no memory snapshot"),
            (_Pve(status="stopped"), "qemu", "VM 100 is not running"),
            (
                _Pve(config={"scsi0": "local-lvm:vm-100-disk-0", "hostpci0": "0000:01:00"}),
                "qemu",
                "VM 100 has PCI passthrough (hostpci0)",
            ),
            (
                _Pve(avail=5 * GB),
                "qemu",
                "storage local-lvm has 5.0 GB free, the VM's memory and the floor need 6.0 GB",
            ),
            (
                _Pve(
                    config={
                        "scsi0": "local-lvm:vm-100-disk-0",
                        "memory": "2048",
                        "vmstate_storage": "state",
                    }
                ),
                "qemu",
                "storage state has 1.0 GB free, the VM's memory and the floor need 4.0 GB",
            ),
        ],
        ids=["container", "stopped", "passthrough", "no-space", "state-storage"],
    )
    async def test_falls_back_to_disk_only(self, client, vm_type, reason):
        handle, notes = await _create(client, vm_type=vm_type)
        assert not handle.include_ram
        assert notes == [f"memory not included: {reason}"]
        assert "vmstate" not in client.created[0]

    async def test_capabilities_report_it(self):
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            ok = await PROXMOX.capabilities(_vm(_Pve()))
            stopped = await PROXMOX.capabilities(_vm(_Pve(status="stopped")))
        assert ok.can_include_ram
        assert "ram_reason" not in ok.details
        assert stopped.can_snapshot
        assert not stopped.can_include_ram
        assert stopped.details["ram_reason"] == "VM 100 is not running"

    async def test_the_step_passes_the_timeout(self):
        client = _Pve()
        await snapshot_step.create_snapshot(
            client, "pve1", 100, 7, action_key="x", include_ram=True, task_timeout=900
        )
        assert client.created[0]["vmstate"] is True
        assert client.waits == [{"timeout": 900}]


class TestTheRollback:
    async def test_a_running_guest_is_not_started(self):
        client = _Pve(status="running")
        await rollback_step.revert_and_start(client, "pve1", 100, "snap")
        assert client.started == 0

    async def test_a_stopped_guest_is_started(self):
        client = _Pve(status="stopped")
        await rollback_step.revert_and_start(client, "pve1", 100, "snap")
        assert client.started == 1

    async def test_an_unreadable_status_starts_the_guest(self):
        client = _Pve()

        async def _boom(*_a, **_kw):
            raise RuntimeError("500")

        client.get_vm_status = _boom
        await rollback_step.revert_and_start(client, "pve1", 100, "snap")
        assert client.started == 1

    async def test_the_ssh_wait_still_runs(self):
        client = _Pve(status="running")
        wait = AsyncMock(return_value={"success": True})
        with patch.object(rollback_step, "wait_for_host", wait):
            result = await rollback_step.rollback_to_snapshot(
                client, "pve1", 100, "snap", object(), "/k", object()
            )
        assert result == {"success": True}
        assert client.started == 0
        wait.assert_awaited_once()


# ---------------------------------------------------------------------------
# The run log
# ---------------------------------------------------------------------------


@pytest.mark.integration
@pytest.mark.usefixtures("sample_pack")
class TestTheRunLog:
    async def _run(self, db, *, memory: bool, status: str = "running"):
        from unittest.mock import MagicMock

        from sqlalchemy import select

        from app.models.action_run import ActionHostRun
        from app.tasks.action_host import _run_action_host_async
        from tests.action_fixtures import _make_destructive_run, _runner

        client = _Pve(status=status)
        client.config = {"scsi0": "local-lvm:vm-801-disk-0", "memory": "1024"}
        run_id, hr_id, _, _ = await _make_destructive_run(db, verify_enabled=False)
        with (
            patch("app.proxmox.client.ProxmoxClient", return_value=client),
            patch.object(precheck, "include_memory", return_value=memory),
            patch("app.ansible_runtime.runner.run_ansible", MagicMock(return_value=_runner())),
            patch("app.workflows.steps.cleanup.delete_snapshot", AsyncMock()),
        ):
            await _run_action_host_async(run_id, hr_id)
        hr = (
            await db.execute(
                select(ActionHostRun)
                .where(ActionHostRun.id == hr_id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        return client, hr

    async def test_with_memory(self, db, fake_redis):
        client, hr = await self._run(db, memory=True)
        assert hr.status == "succeeded"
        assert client.created[0]["vmstate"] is True
        assert f"[snapshot] created {hr.snapshot_name} on pve1/801 (with memory)" in hr.output

    async def test_fallback_is_logged(self, db, fake_redis):
        client, hr = await self._run(db, memory=True, status="stopped")
        assert "vmstate" not in client.created[0]
        assert "[snapshot] memory not included: VM 801 is not running" in hr.output
        assert f"[snapshot] created {hr.snapshot_name} on pve1/801\n" in hr.output + "\n"

    async def test_setting_off_logs_as_before(self, db, fake_redis):
        client, hr = await self._run(db, memory=False)
        assert "vmstate" not in client.created[0]
        assert "memory" not in hr.output
        assert f"[snapshot] created {hr.snapshot_name} on pve1/801" in hr.output
