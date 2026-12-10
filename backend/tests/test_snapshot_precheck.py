# ruff: noqa: F811 - the fixtures imported from tests.action_fixtures are requested by name
"""C-005: a destructive run is refused for a host that cannot be snapshotted.

The Proxmox capability check (``app.snapshots.proxmox``), the pre-check
around it (``app.snapshots.precheck``), both executors refusing before the
playbook, the ``warn`` setting, the snapshot-check route and the schedule
readiness list.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select

from app.models.action_run import ActionHostRun, ActionRun
from app.snapshots import precheck
from app.snapshots.proxmox import PROXMOX, vm_ref
from tests.action_fixtures import (
    _make_destructive_run,
    _make_simple_run,
    _runner,
    bypass_preflight,  # noqa: F401
    fake_proxmox,  # noqa: F401
    fake_redis,  # noqa: F401
    fake_verify_pass,  # noqa: F401
    patch_task_session,  # noqa: F401
)
from tests.conftest import create_group, create_host, create_ssh_key
from tests.snapshot_capable import refuse_on_unsnapshottable, warn_on_unsnapshottable

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sample_pack")]


@pytest.fixture(autouse=True)
def _refuse():
    """These tests are about the refusal, so they set ``refuse``; the
    tests of ``warn`` patch it again inside."""
    with refuse_on_unsnapshottable():
        yield


GB = 1024**3


class _Pve:
    """A Proxmox client answering the two reads the check makes."""

    def __init__(self, config=None, storage=None, error=None):
        self.config = {"scsi0": "local-lvm:vm-100-disk-0,size=32G"} if config is None else config
        self.storage = (
            [{"storage": "local-lvm", "type": "lvmthin", "avail": 100 * GB}]
            if storage is None
            else storage
        )
        self.error = error
        self.calls = 0

    async def get_vm_config(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        self.calls += 1
        if self.error:
            raise self.error
        return self.config

    async def list_node_storage(self, pve_node):  # noqa: ARG002
        return self.storage

    async def get_vm_status(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        return {"status": "running"}


def _vm(client, vm_type="qemu"):
    return vm_ref(1, client=client, pve_node="pve1", vmid=100, vm_type=vm_type, node_name="lab")


async def _check(client, vm_type="qemu", floor_gb=2):
    with patch.object(precheck, "min_free_bytes", return_value=floor_gb * GB):
        return await precheck.check_vm(PROXMOX, _vm(client, vm_type))


# ---------------------------------------------------------------------------
# The capability check
# ---------------------------------------------------------------------------


class TestTheProxmoxCheck:
    async def test_a_vm_on_thin_storage_can_snapshot(self):
        result = await _check(_Pve())
        assert result.ok
        assert result.reasons == ()
        assert result.free_bytes == 100 * GB
        assert result.can_include_ram
        assert result.provider_kind == "proxmox"

    async def test_a_node_that_does_not_answer(self):
        result = await _check(_Pve(error=RuntimeError("401 Unauthorized")))
        assert not result.ok
        assert result.reasons == ("Proxmox node lab did not answer: 401 Unauthorized",)

    async def test_a_guest_with_no_disks(self):
        result = await _check(_Pve(config={"ide2": "local:iso/debian.iso,media=cdrom"}))
        assert not result.ok
        assert result.reasons == ("qemu 100 has no disks to snapshot",)

    async def test_a_raw_image_on_directory_storage(self):
        result = await _check(
            _Pve(
                config={"scsi0": "local:100/vm-100-disk-0.raw"},
                storage=[{"storage": "local", "type": "dir", "avail": 50 * GB}],
            )
        )
        assert not result.ok
        assert result.reasons == (
            "disk scsi0 is a raw image on dir storage local, which cannot snapshot a VM",
        )

    async def test_a_qcow2_image_on_directory_storage_can(self):
        result = await _check(
            _Pve(
                config={"scsi0": "local:100/vm-100-disk-0.qcow2"},
                storage=[{"storage": "local", "type": "dir", "avail": 50 * GB}],
            )
        )
        assert result.ok

    async def test_a_container_on_directory_storage(self):
        result = await _check(
            _Pve(
                config={"rootfs": "local:100/vm-100-disk-0.raw,size=8G"},
                storage=[{"storage": "local", "type": "dir", "avail": 50 * GB}],
            ),
            vm_type="lxc",
        )
        assert not result.ok
        assert result.reasons == (
            "disk rootfs is on dir storage local, which cannot snapshot a container",
        )
        assert not result.can_include_ram

    async def test_an_unknown_storage_type_is_not_refused(self):
        result = await _check(
            _Pve(
                config={"scsi0": "fancy:vm-100-disk-0"},
                storage=[{"storage": "fancy", "type": "newfs", "avail": 50 * GB}],
            )
        )
        assert result.ok
        assert result.capabilities.details["unknown_storage"] == ["fancy (newfs)"]

    async def test_a_token_that_sees_no_storage_is_let_through_with_a_note(self):
        """Proxmox answers an empty storage list to a token without
        Datastore.Audit. The run goes on, but the log must say the storage
        and free-space checks were not made (stage 4 review, on a real node)."""
        result = await _check(_Pve(config={"scsi0": "zfs-vm:vm-801-disk-0"}, storage=[]))
        assert result.ok
        (note,) = result.notes
        assert note.startswith("storage zfs-vm (type not reported) not checked")
        assert "Datastore.Audit" in note

    async def test_a_known_storage_has_no_note(self):
        result = await _check(
            _Pve(storage=[{"storage": "local-lvm", "type": "lvmthin", "avail": 50 * GB}])
        )
        assert result.ok
        assert result.notes == ()

    async def test_free_space_under_the_floor(self):
        result = await _check(
            _Pve(storage=[{"storage": "local-lvm", "type": "lvmthin", "avail": GB}])
        )
        assert not result.ok
        assert result.reasons == ("storage local-lvm has 1.0 GB free, under the 2 GB floor",)

    async def test_a_floor_of_zero_turns_the_space_check_off(self):
        result = await _check(
            _Pve(storage=[{"storage": "local-lvm", "type": "lvmthin", "avail": GB}]), floor_gb=0
        )
        assert result.ok

    async def test_free_bytes_is_the_smallest_storage(self):
        result = await _check(
            _Pve(
                config={
                    "scsi0": "local-lvm:vm-100-disk-0",
                    "scsi1": "tank:vm-100-disk-1",
                },
                storage=[
                    {"storage": "local-lvm", "type": "lvmthin", "avail": 80 * GB},
                    {"storage": "tank", "type": "zfspool", "avail": 30 * GB},
                ],
            )
        )
        assert result.ok
        assert result.free_bytes == 30 * GB


class TestThePrecheck:
    async def test_no_provider_is_no_mapping(self):
        result = await precheck.check_vm(None, None)
        assert not result.ok
        assert result.reasons == ("host has no VM mapping",)

    async def test_a_provider_that_raises_is_a_reason(self):
        provider = MagicMock(kind="odd")

        async def _boom(*_a, **_kw):
            raise ValueError("bad answer")

        provider.capabilities = _boom
        result = await precheck.check_vm(provider, _vm(None))
        assert not result.ok
        assert result.reasons == ("odd capability check failed: bad answer",)

    async def test_a_provider_that_hangs_times_out(self):
        import asyncio

        provider = MagicMock(kind="slow")

        async def _hang(*_a, **_kw):
            await asyncio.sleep(5)

        provider.capabilities = _hang
        result = await precheck.check_vm(provider, _vm(None), timeout=0.05)
        assert not result.ok
        assert result.reasons == ("slow provider did not answer within 0.05 s",)

    async def test_an_unmapped_host(self, db):
        key = await create_ssh_key(db)
        host = await create_host(db, ssh_key_id=key.id, hostname="bare-metal")
        result = await precheck.check_snapshot_possible(db, host.id)
        assert not result.ok
        assert result.reasons == ("host has no VM mapping",)

    def test_the_refusal_text(self):
        result = precheck.PrecheckResult(ok=False, reasons=("a", "b"))
        assert precheck.refusal("web1", result) == (
            "Refused: no snapshot is possible for web1 (a; b). Run with snapshots turned off "
            "to proceed without a rollback point."
        )


# ---------------------------------------------------------------------------
# The host executor
# ---------------------------------------------------------------------------


async def _row(db, hr_id):
    return (
        await db.execute(
            select(ActionHostRun)
            .where(ActionHostRun.id == hr_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()


async def _unmapped_destructive_run(db, **kwargs):
    key = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=key.id, hostname="unmapped-host")
    run = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0",
        host_id=host.id,
        parameters=kwargs.pop("parameters", {}),
        parallelism=1,
        status="queued",
        **kwargs,
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(action_run_id=run.id, host_id=host.id, status="queued")
    db.add(hr)
    await db.commit()
    return run.id, hr.id


class TestTheHostExecutor:
    async def test_an_unmapped_host_is_refused_before_the_playbook(self, db, fake_redis):
        from app.tasks.action_host import _run_action_host_async

        run_id, hr_id = await _unmapped_destructive_run(db)
        run_ansible = MagicMock(return_value=_runner())
        with patch("app.ansible_runtime.runner.run_ansible", run_ansible):
            await _run_action_host_async(run_id, hr_id)

        run_ansible.assert_not_called()
        hr = await _row(db, hr_id)
        assert hr.status == "failed"
        assert hr.error_message == (
            "Refused: no snapshot is possible for unmapped-host (host has no VM mapping). "
            "Run with snapshots turned off to proceed without a rollback point."
        )
        assert "[snapshot] not possible: host has no VM mapping" in hr.output
        assert "PLAY" not in hr.output

    @pytest.mark.parametrize(
        ("storage", "reason"),
        [
            (
                [{"storage": "local-lvm", "type": "lvm", "avail": 100 * GB}],
                "disk scsi0 is a raw image on lvm storage local-lvm, which cannot snapshot a VM",
            ),
            (
                [{"storage": "local-lvm", "type": "lvmthin", "avail": GB // 2}],
                "storage local-lvm has 0.5 GB free, under the 2 GB floor",
            ),
        ],
        ids=["unsupported-storage", "no-space"],
    )
    async def test_a_mapped_vm_that_cannot_snapshot_is_refused(
        self, db, fake_redis, fake_proxmox, storage, reason
    ):
        from app.tasks.action_host import _run_action_host_async

        run_id, hr_id, _, _ = await _make_destructive_run(db)
        run_ansible = MagicMock(return_value=_runner())
        with (
            patch.object(type(fake_proxmox), "list_node_storage", _returns(storage)),
            patch("app.ansible_runtime.runner.run_ansible", run_ansible),
        ):
            await _run_action_host_async(run_id, hr_id)

        run_ansible.assert_not_called()
        assert fake_proxmox.created == []
        hr = await _row(db, hr_id)
        assert hr.status == "failed"
        assert reason in hr.error_message
        assert hr.error_message.startswith("Refused: no snapshot is possible for envelope-host")

    async def test_warn_runs_and_logs_the_reasons(self, db, fake_redis):
        from app.tasks.action_host import _run_action_host_async

        run_id, hr_id = await _unmapped_destructive_run(db)
        run_ansible = MagicMock(return_value=_runner())
        with (
            warn_on_unsnapshottable(),
            patch("app.ansible_runtime.runner.run_ansible", run_ansible),
        ):
            await _run_action_host_async(run_id, hr_id)

        run_ansible.assert_called_once()
        hr = await _row(db, hr_id)
        assert hr.status == "succeeded"
        assert (
            "[snapshot] not possible: host has no VM mapping "
            "(actions.unsnapshottable_host=warn: running without a rollback point)"
        ) in hr.output

    @pytest.mark.parametrize(
        "kwargs",
        [{"snapshot_enabled": False}, {"parameters": {"__dry_run": True}}],
        ids=["snapshots-off", "dry-run"],
    )
    async def test_no_capability_call_without_a_snapshot(self, db, fake_redis, kwargs):
        from app.tasks.action_host import _run_action_host_async

        run_id, hr_id = await _unmapped_destructive_run(db, **kwargs)
        check = MagicMock()
        with (
            patch.object(precheck, "check_vm", check),
            patch("app.ansible_runtime.runner.run_ansible", return_value=_runner()),
        ):
            await _run_action_host_async(run_id, hr_id)

        check.assert_not_called()
        assert (await _row(db, hr_id)).status == "succeeded"

    async def test_no_capability_call_for_a_non_destructive_action(self, db, fake_redis):
        from app.tasks.action_host import _run_action_host_async

        run_id, hr_id = await _make_simple_run(db)
        await db.execute(
            ActionRun.__table__.update().where(ActionRun.id == run_id).values(snapshot_enabled=True)
        )
        await db.commit()
        check = MagicMock()
        with (
            _not_destructive("linux-upgrade"),
            patch.object(precheck, "check_vm", check),
            patch("app.ansible_runtime.runner.run_ansible", return_value=_runner()),
        ):
            await _run_action_host_async(run_id, hr_id)

        check.assert_not_called()
        assert (await _row(db, hr_id)).status == "succeeded"


def _not_destructive(key):
    """The sample pack's actions are all destructive: make one not."""
    from dataclasses import replace

    from app.actions.registry import ACTION_REGISTRY

    return patch.dict(ACTION_REGISTRY, {key: replace(ACTION_REGISTRY[key], destructive=False)})


def _returns(value):
    async def _f(self, *_a, **_kw):  # noqa: ARG001
        return value

    return _f


# ---------------------------------------------------------------------------
# The group executor
# ---------------------------------------------------------------------------


class TestTheGroupExecutor:
    async def test_a_refused_member_fails_and_the_other_runs(
        self, db, fake_redis, fake_proxmox, fake_verify_pass
    ):
        from app.tasks.action_group import _run_action_group_async
        from tests.action_fixtures import _seed_proxmox_node, _seed_vm_mapping

        key = await create_ssh_key(db)
        group = await create_group(db)
        mapped = await create_host(
            db, hostname="pc-mapped", ssh_key_id=key.id, group_ids=[group.id]
        )
        bare = await create_host(db, hostname="pc-bare", ssh_key_id=key.id, group_ids=[group.id])
        await _seed_vm_mapping(db, mapped.id, await _seed_proxmox_node(db), vmid=311)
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

        seen: list[list[str]] = []

        def _run(*, inventory_json, **_kwargs):
            import json

            seen.append(sorted(json.loads(inventory_json)["all"]["hosts"]))
            return _runner()

        with patch("app.ansible_runtime.runner.run_ansible", side_effect=_run):
            await _run_action_group_async(run.id)

        assert seen == [["pc-mapped"]]
        rows = {
            r.host_id: r
            for r in (
                await db.execute(
                    select(ActionHostRun)
                    .where(ActionHostRun.action_run_id == run.id)
                    .execution_options(populate_existing=True)
                )
            ).scalars()
        }
        assert rows[bare.id].status == "failed"
        assert rows[bare.id].error_message.startswith(
            "Refused: no snapshot is possible for pc-bare (host has no VM mapping)"
        )
        assert rows[mapped.id].status == "succeeded"
        assert [c[1] for c in fake_proxmox.created] == [311]

    async def test_every_member_refused_never_starts_the_playbook(self, db, fake_redis):
        from app.tasks.action_group import _run_action_group_async

        key = await create_ssh_key(db)
        group = await create_group(db)
        await create_host(db, hostname="pc-a", ssh_key_id=key.id, group_ids=[group.id])
        await create_host(db, hostname="pc-b", ssh_key_id=key.id, group_ids=[group.id])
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

        run_ansible = MagicMock(return_value=_runner())
        with patch("app.ansible_runtime.runner.run_ansible", run_ansible):
            await _run_action_group_async(run.id)

        run_ansible.assert_not_called()
        after = (
            await db.execute(
                select(ActionRun)
                .where(ActionRun.id == run.id)
                .execution_options(populate_existing=True)
            )
        ).scalar_one()
        assert after.status == "failed"


# ---------------------------------------------------------------------------
# The route and the readiness list
# ---------------------------------------------------------------------------


class TestTheRoutes:
    async def test_snapshot_check_for_an_unmapped_host(self, db, superuser_client):
        key = await create_ssh_key(db)
        host = await create_host(db, ssh_key_id=key.id, hostname="route-bare")
        await db.commit()
        resp = await superuser_client.get(f"/api/hosts/{host.id}/snapshot-check")
        assert resp.status_code == 200
        assert resp.json() == {
            "ok": False,
            "reasons": ["host has no VM mapping"],
            "provider": None,
            "free_bytes": None,
            "can_include_ram": False,
            "policy": "refuse",
        }
        with warn_on_unsnapshottable():
            warned = await superuser_client.get(f"/api/hosts/{host.id}/snapshot-check")
        assert warned.json()["policy"] == "warn"

    async def test_snapshot_check_404(self, superuser_client):
        resp = await superuser_client.get("/api/hosts/999999/snapshot-check")
        assert resp.status_code == 404

    async def test_readiness_lists_a_schedule_on_an_unmapped_host(self, db, superuser_client):
        from app.models.scheduled_action import ScheduledAction

        key = await create_ssh_key(db)
        host = await create_host(db, ssh_key_id=key.id, hostname="sched-bare")
        off = await create_host(db, ssh_key_id=key.id, hostname="sched-off")
        idle = await create_host(db, ssh_key_id=key.id, hostname="sched-idle")
        group = await create_group(db)
        await create_host(db, hostname="sched-member", ssh_key_id=key.id, group_ids=[group.id])
        for kind, target, action, snap, enabled in [
            ("host", host.id, "linux-upgrade", True, True),
            ("group", group.id, "linux-upgrade", True, True),
            ("host", off.id, "linux-upgrade", False, True),  # snapshots off
            ("host", idle.id, "linux-upgrade", True, False),  # disabled
            ("host", host.id, "example", True, True),  # not destructive
        ]:
            db.add(
                ScheduledAction(
                    target_kind=kind,
                    target_id=target,
                    action_key=action,
                    schedule_cron="0 3 * * *",
                    enabled=enabled,
                    snapshot_enabled=snap,
                )
            )
        await db.commit()

        with _not_destructive("example"):
            resp = await superuser_client.get("/api/actions/snapshot-readiness")
        assert resp.status_code == 200
        body = resp.json()
        assert body["policy"] == "refuse"
        listed = [
            (s["target_kind"], [h["hostname"] for h in s["hosts"]]) for s in body["schedules"]
        ]
        assert listed == [("host", ["sched-bare"]), ("group", ["sched-member"])]
        assert body["schedules"][0]["hosts"][0]["reasons"] == ["host has no VM mapping"]


def test_warn_is_the_default():
    """Dennis chose warn for the first release (A-10): an upgrade changes
    nothing for hosts that cannot be snapshotted until refuse is set."""
    from app.settings_service import SETTING_DEFINITIONS

    assert SETTING_DEFINITIONS["actions.unsnapshottable_host"]["default"] == "warn"


# ---------------------------------------------------------------------------
# C-068 (PR-35): bounded checks for large groups
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_readiness_cache():
    from app.actions.snapshot_readiness import clear_cache

    clear_cache()
    yield
    clear_cache()


class _BusyPve:
    """One Proxmox node shared by every guest, counting calls in flight."""

    def __init__(self, *, memory_mb=4096, avail=100 * GB, storage_delay=0.0, down=None):
        self.memory_mb = memory_mb
        self.avail = avail
        self.storage_delay = storage_delay
        self.down = down
        self.in_flight = 0
        self.peak = 0
        self.storage_reads = 0

    async def _call(self, delay=0.001):
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        try:
            await asyncio.sleep(delay)
        finally:
            self.in_flight -= 1

    async def list_node_storage(self, pve_node):  # noqa: ARG002
        self.storage_reads += 1
        if self.down == "hang":
            await asyncio.sleep(3600)
        if self.down:
            raise ConnectionError(self.down)
        await self._call(self.storage_delay)
        return [{"storage": "local-lvm", "type": "lvmthin", "avail": self.avail}]

    async def get_vm_config(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        await self._call()
        return {"scsi0": f"local-lvm:vm-{vmid}-disk-0,size=16G", "memory": str(self.memory_mb)}

    async def get_vm_status(self, pve_node, vmid, *, vm_type="qemu"):  # noqa: ARG002
        await self._call()
        return {"status": "running"}


def _members(client, n):
    return {
        i: (
            PROXMOX,
            vm_ref(
                i, client=client, pve_node="pve1", vmid=1000 + i, vm_type="qemu", node_name="lab"
            ),
        )
        for i in range(1, n + 1)
    }


class TestLargeGroups:
    async def test_200_members_make_a_bounded_number_of_calls_at_once(self):
        client = _BusyPve()
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            results = await precheck.check_many(_members(client, 200))
        assert all(r.ok for r in results.values())
        assert len(results) == 200
        assert client.peak <= precheck.MAX_CONCURRENT
        assert client.storage_reads == 1, "the node's storage is read once"

    async def test_a_node_that_does_not_answer_costs_one_read_and_ends_in_time(self):
        import time

        client = _BusyPve(down="hang")
        started = time.monotonic()
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            results = await precheck.check_many(_members(client, 200), timeout=30, deadline=0.3)
        assert time.monotonic() - started < 2
        assert not any(r.ok for r in results.values())
        assert {r.reasons for r in results.values()} == {
            ("the snapshot check did not finish within 0.3 s",)
        }
        assert client.storage_reads == 1

    async def test_a_check_that_raises_is_logged_with_its_own_reason(self, caplog):
        import logging

        client = _BusyPve()

        async def broken(*_args, **_kwargs):
            raise RuntimeError("provider bug")

        with (
            patch.object(precheck, "check_vm", new=broken),
            caplog.at_level(logging.ERROR, logger="app.snapshots.precheck"),
        ):
            results = await precheck.check_many(_members(client, 3))
        assert {r.reasons for r in results.values()} == {(precheck.CHECK_FAILED,)}
        assert any(r.exc_info and "provider bug" in str(r.exc_info[1]) for r in caplog.records)

    async def test_a_node_that_refuses_fails_every_member_fast(self):
        client = _BusyPve(down="connection refused")
        results = await precheck.check_many(_members(client, 50))
        assert client.storage_reads == 1
        reasons = {r.reasons for r in results.values()}
        assert reasons == {("Proxmox node lab did not answer: connection refused",)}

    async def test_members_that_fit_alone_but_not_together(self):
        """20 guests of 16 GB, each fitting alone on 100 GB free: only as
        many keep their memory as the storage holds together."""
        client = _BusyPve(memory_mb=16 * 1024, avail=100 * GB)
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            alone = await precheck.check_vm(*_members(client, 1)[1])
            results = await precheck.check_many(_members(client, 20))
        assert alone.can_include_ram
        with_ram = [h for h, r in sorted(results.items()) if r.can_include_ram]
        assert with_ram == [1, 2, 3, 4, 5, 6], "6 x 16 GB + 2 GB floor < 100 GB; 7 do not fit"
        refused = results[7].capabilities.details["ram_reason"]
        assert refused.startswith("storage local-lvm has 100.0 GB free, and the memory of 7 guests")
        assert all(r.ok for r in results.values()), "the disk snapshots still go ahead"

    async def test_create_takes_the_precheck_answer_instead_of_asking_again(self):
        from app.snapshots import create_kwargs
        from app.snapshots.provider import Capabilities

        caps = Capabilities(
            can_snapshot=True, can_include_ram=False, details={"ram_reason": "together too big"}
        )
        notes: list[str] = []
        with (
            patch.object(PROXMOX, "memory_plan", side_effect=AssertionError("asked again")),
            patch(
                "app.workflows.steps.snapshot.create_snapshot",
                new=AsyncMock(return_value="unbork-7-x"),
            ),
        ):
            handle = await PROXMOX.create(
                _vm(_Pve()),
                label="example",
                run_id=7,
                include_ram=True,
                on_wait=notes.append,
                **create_kwargs(PROXMOX, caps),
            )
        assert not handle.include_ram
        assert notes == ["memory not included: together too big"]

    def test_create_kwargs_leaves_an_older_provider_alone(self):
        from app.snapshots import create_kwargs
        from app.snapshots.provider import Capabilities

        class Old:
            async def create(self, vm, *, label, run_id, name_prefix, include_ram=False):
                pass

        caps = Capabilities(can_snapshot=True)
        assert create_kwargs(Old(), caps) == {}
        assert create_kwargs(PROXMOX, caps) == {"capabilities": caps}
        assert create_kwargs(PROXMOX, None) == {}

    async def test_members_are_resolved_once_per_run_in_one_query(self, db):
        from app.tasks.action_group import _HostCtx, _resolve_members
        from tests.action_fixtures import _seed_proxmox_node, _seed_vm_mapping

        key = await create_ssh_key(db)
        node = await _seed_proxmox_node(db)
        hosts = [await create_host(db, hostname=f"res-{i}", ssh_key_id=key.id) for i in range(5)]
        for i, h in enumerate(hosts[:3]):
            await _seed_vm_mapping(db, h.id, node, vmid=500 + i)
        await db.commit()
        ctxs = [_HostCtx(h.id, 9000 + i, h.hostname) for i, h in enumerate(hosts)]

        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def shared():
            yield db

        import app.snapshots as snapshots

        real = snapshots.providers_for
        calls: list[list[int]] = []

        async def counting(db_, host_ids):
            calls.append(list(host_ids))
            return await real(db_, host_ids)

        with (
            patch("app.db.task_session", new=shared),
            patch.object(snapshots, "providers_for", new=counting),
            patch.object(PROXMOX, "resolve", side_effect=AssertionError("one by one")),
        ):
            first = await _resolve_members(ctxs)
            again = await _resolve_members(ctxs)
            await _resolve_members(ctxs)
        assert len(calls) == 1
        assert first == again
        assert sorted(first) == sorted(h.id for h in hosts[:3])
        assert {first[h.id][1].ref["vmid"] for h in hosts[:3]} == {500, 501, 502}

    async def test_the_readiness_list_is_cached(self, db, superuser_client):
        from app.models.scheduled_action import ScheduledAction

        key = await create_ssh_key(db)
        group = await create_group(db)
        for i in range(30):
            await create_host(db, hostname=f"ready-{i}", ssh_key_id=key.id, group_ids=[group.id])
        db.add(
            ScheduledAction(
                target_kind="group",
                target_id=group.id,
                action_key="linux-upgrade",
                schedule_cron="0 3 * * *",
                enabled=True,
                snapshot_enabled=True,
            )
        )
        await db.commit()

        import app.actions.snapshot_readiness as readiness

        real = readiness.blocked_schedules
        computed = []

        async def counting(*args, **kwargs):
            computed.append(1)
            return await real(*args, **kwargs)

        with patch.object(readiness, "blocked_schedules", new=counting):
            first = await superuser_client.get("/api/actions/snapshot-readiness")
            second = await superuser_client.get("/api/actions/snapshot-readiness")
        assert first.json() == second.json()
        assert len(first.json()["schedules"][0]["hosts"]) == 30
        assert computed == [1], "the second visit is served from the cache"

    async def test_a_partial_readiness_answer_is_not_cached(self, db):
        import app.actions.snapshot_readiness as readiness

        late = precheck.NOT_CHECKED.format(seconds=30)
        computed = []

        async def partial(*_args, **_kwargs):
            computed.append(1)
            entry = readiness.BlockedSchedule(1, "linux-upgrade", "group", 1, "0 3 * * *")
            entry.hosts.append(readiness.RefusedHost(1, "slow-host", [late]))
            return [entry]

        with patch.object(readiness, "blocked_schedules", new=partial):
            await readiness.cached_blocked_schedules(db, host_ids={1})
            await readiness.cached_blocked_schedules(db, host_ids={1})
        assert computed == [1, 1]
