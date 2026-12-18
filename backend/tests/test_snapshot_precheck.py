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

        computed = []

        async def partial(*_args, **_kwargs):
            computed.append(1)
            entry = readiness.BlockedSchedule(1, "linux-upgrade", "group", 1, "0 3 * * *")
            entry.unchecked.append(readiness.UncheckedHost(1, "slow-host"))
            return [entry]

        with patch.object(readiness, "blocked_schedules", new=partial):
            await readiness.cached_blocked_schedules(db, host_ids={1})
            await readiness.cached_blocked_schedules(db, host_ids={1})
        assert computed == [1, 1]


# ---------------------------------------------------------------------------
# C-070 (PR-40): the readiness list says "not checked", and shares its work
# ---------------------------------------------------------------------------


async def _group_schedule(db, count: int, prefix: str):
    from app.models.scheduled_action import ScheduledAction

    key = await create_ssh_key(db)
    group = await create_group(db)
    hosts = [
        await create_host(db, hostname=f"{prefix}-{i:02d}", ssh_key_id=key.id, group_ids=[group.id])
        for i in range(count)
    ]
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
    return hosts


def _checks_only(reached: set[int] | None, seen: list[list[int]]):
    """A ``check_many`` that refuses each host it reaches, records the order
    it was asked in, and leaves the rest not checked."""
    late = precheck.PrecheckResult(ok=False, reasons=(precheck.NOT_CHECKED.format(seconds=30),))
    refused = precheck.PrecheckResult(ok=False, reasons=("host has no VM mapping",))

    async def fake(resolved, **_kw):
        order = list(resolved)
        seen.append(order)
        return {h: refused if reached is None or h in reached else late for h in order}

    return fake


class TestReadinessNotChecked:
    async def test_unchecked_hosts_are_listed_apart_from_refused_ones(self, db, superuser_client):
        hosts = await _group_schedule(db, 4, "nc")
        reached = {hosts[0].id, hosts[1].id}
        with patch("app.snapshots.precheck.check_many", new=_checks_only(reached, [])):
            resp = await superuser_client.get("/api/actions/snapshot-readiness")
        [schedule] = resp.json()["schedules"]
        assert [h["hostname"] for h in schedule["hosts"]] == ["nc-00", "nc-01"]
        assert schedule["unchecked"] == [
            {"host_id": hosts[2].id, "hostname": "nc-02"},
            {"host_id": hosts[3].id, "hostname": "nc-03"},
        ]

    async def test_a_schedule_with_only_unchecked_hosts_is_still_listed(self, db):
        import app.actions.snapshot_readiness as readiness

        await _group_schedule(db, 2, "only")
        with patch("app.snapshots.precheck.check_many", new=_checks_only(set(), [])):
            [entry] = await readiness.blocked_schedules(db)
        assert entry.hosts == []
        assert [h.hostname for h in entry.unchecked] == ["only-00", "only-01"]

    async def test_the_next_list_checks_the_unchecked_hosts_first(self, db):
        import app.actions.snapshot_readiness as readiness

        hosts = await _group_schedule(db, 5, "tail")
        ids = [h.id for h in hosts]
        seen: list[list[int]] = []
        with patch("app.snapshots.precheck.check_many", new=_checks_only(set(ids[:2]), seen)):
            await readiness.blocked_schedules(db)
        with patch("app.snapshots.precheck.check_many", new=_checks_only(None, seen)):
            await readiness.blocked_schedules(db)
        assert seen[0] == ids
        assert seen[1] == ids[2:] + ids[:2]

    async def test_concurrent_misses_share_one_computation(self, db):
        import app.actions.snapshot_readiness as readiness

        computed = []
        release = asyncio.Event()

        async def slow(*_args, **_kwargs):
            computed.append(1)
            await release.wait()
            return []

        with patch.object(readiness, "blocked_schedules", new=slow):
            first = asyncio.ensure_future(readiness.cached_blocked_schedules(db, host_ids={1}))
            second = asyncio.ensure_future(readiness.cached_blocked_schedules(db, host_ids={1}))
            await asyncio.sleep(0.01)
            release.set()
            assert await first == [] and await second == []
        assert computed == [1]

    async def test_a_waiter_computes_itself_when_the_first_request_goes_away(self, db):
        import app.actions.snapshot_readiness as readiness

        computed = []
        started = asyncio.Event()

        async def first_hangs(*_args, **_kwargs):
            computed.append(1)
            if len(computed) == 1:
                started.set()
                await asyncio.sleep(3600)
            return []

        with patch.object(readiness, "blocked_schedules", new=first_hangs):
            first = asyncio.ensure_future(readiness.cached_blocked_schedules(db, host_ids={2}))
            await started.wait()
            second = asyncio.ensure_future(readiness.cached_blocked_schedules(db, host_ids={2}))
            await asyncio.sleep(0.01)
            first.cancel()
            assert await second == []
        assert computed == [1, 1]

    async def test_targets_load_in_two_queries_however_many_schedules(self, db):
        from sqlalchemy import event

        import app.actions.snapshot_readiness as readiness
        from app.models.scheduled_action import ScheduledAction

        key = await create_ssh_key(db)
        schedules = []
        for i in range(6):
            group = await create_group(db)
            host = await create_host(db, hostname=f"q-{i}", ssh_key_id=key.id, group_ids=[group.id])
            for kind, target in (("group", group.id), ("host", host.id)):
                sa = ScheduledAction(
                    target_kind=kind,
                    target_id=target,
                    action_key="linux-upgrade",
                    schedule_cron="0 3 * * *",
                    enabled=True,
                    snapshot_enabled=True,
                )
                db.add(sa)
                schedules.append(sa)
        await db.flush()

        statements: list[str] = []

        def count(_conn, _cursor, statement, *_args):
            statements.append(statement)

        engine = db.bind.sync_engine if hasattr(db.bind, "sync_engine") else db.get_bind()
        event.listen(engine, "before_cursor_execute", count)
        try:
            found = await readiness._targets_of(db, schedules)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        assert len(statements) == 2
        assert [[name for _id, name in found[sa.id]] for sa in schedules[:2]] == [["q-0"], ["q-0"]]


# ---------------------------------------------------------------------------
# C-071 (PR-41): one pre-check per run for per-host fan-out
# ---------------------------------------------------------------------------


class _HashRedis:
    """Just the hash commands the run pre-check uses."""

    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttl: dict[str, int] = {}

    def hset(self, key, mapping):
        self.hashes.setdefault(key, {}).update(mapping)

    def expire(self, key, seconds):
        self.ttl[key] = seconds

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)


class TestRunPrecheck:
    async def test_the_run_answer_keeps_the_memory_allotment(self):
        client = _BusyPve(memory_mb=16 * 1024, avail=100 * GB)
        members = _members(client, 20)
        r = _HashRedis()
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            results = await precheck.check_many(members)
        precheck.store_run(r, 7, results, ttl=600)

        loaded = {h: precheck.load_run(r, 7, h, *members[h]) for h in members}
        with_ram = [h for h, res in sorted(loaded.items()) if res.can_include_ram]
        assert with_ram == [1, 2, 3, 4, 5, 6]
        assert all(res.ok for res in loaded.values())
        assert loaded[7].capabilities.details["ram_reason"].startswith("storage local-lvm")
        assert loaded[1].provider is PROXMOX and loaded[1].vm == members[1][1]
        assert r.ttl["action_precheck:7"] == 600

    async def test_late_and_unmapped_answers_are_left_to_the_host(self):
        client = _BusyPve()
        members = _members(client, 2)
        late = precheck.PrecheckResult(
            ok=False, reasons=(precheck.NOT_CHECKED.format(seconds=90),), vm=members[1][1]
        )
        unmapped = precheck.PrecheckResult(ok=False, reasons=(precheck.NO_MAPPING,))
        r = _HashRedis()
        precheck.store_run(r, 8, {1: late, 3: unmapped}, ttl=600)
        assert r.hashes == {}
        assert precheck.load_run(r, 8, 1, *members[1]) is None

    async def test_an_old_answer_is_checked_again(self):
        """PR-46: a late batch of a long rolling run is not judged on an
        answer from its start."""
        import time

        client = _BusyPve(memory_mb=1024, avail=100 * GB)
        members = _members(client, 1)
        r = _HashRedis()
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            precheck.store_run(r, 12, await precheck.check_many(members), ttl=7200)
        now = time.time()
        age = precheck.RUN_PRECHECK_MAX_AGE_SECONDS
        assert precheck.load_run(r, 12, 1, *members[1], now=now + age - 5) is not None
        assert precheck.load_run(r, 12, 1, *members[1], now=now + age + 5) is None

    async def test_an_answer_without_a_time_is_checked_again(self):
        r = _HashRedis()
        r.hset("action_precheck:13", {"1": '{"ok": true, "reasons": [], "capabilities": null}'})
        assert precheck.load_run(r, 13, 1, None, None) is None

    async def test_an_unreadable_store_means_the_host_checks_itself(self):
        class Broken:
            def hget(self, *_a):
                raise ConnectionError("redis down")

        assert precheck.load_run(Broken(), 9, 1, None, None) is None

    async def test_the_host_task_uses_the_run_answer(self):
        from types import SimpleNamespace

        from app.tasks.action_host import _Envelope, _snapshot_precheck_ok

        client = _BusyPve(memory_mb=16 * 1024, avail=100 * GB)
        members = _members(client, 20)
        r = _HashRedis()
        with patch.object(precheck, "min_free_bytes", return_value=2 * GB):
            precheck.store_run(r, 11, await precheck.check_many(members), ttl=600)

        env = _Envelope(provider=members[9][0], vm=members[9][1])
        ctx = SimpleNamespace(r=r, action_run_id=11)
        spec = SimpleNamespace(host_id=9, host_hostname="m9")
        with (
            patch.object(precheck, "check_vm", side_effect=AssertionError("asked again")),
            patch("app.tasks.action_host._log_step"),
        ):
            assert await _snapshot_precheck_ok(ctx, spec, env) is True
        assert env.capabilities.can_snapshot
        assert env.capabilities.can_include_ram is False, "the 9th of 20 does not fit"

    async def test_without_a_run_answer_the_host_checks_itself(self):
        from types import SimpleNamespace

        from app.tasks.action_host import _Envelope, _snapshot_precheck_ok

        client = _BusyPve()
        members = _members(client, 1)
        env = _Envelope(provider=members[1][0], vm=members[1][1])
        ctx = SimpleNamespace(r=_HashRedis(), action_run_id=12)
        spec = SimpleNamespace(host_id=1, host_hostname="m1")
        with (
            patch.object(precheck, "min_free_bytes", return_value=2 * GB),
            patch("app.tasks.action_host._log_step"),
        ):
            assert await _snapshot_precheck_ok(ctx, spec, env) is True
        assert client.storage_reads == 1


class TestRunPrecheckHosts:
    async def _run(self, db, *, hosts: int, action_key="linux-upgrade", **kw):
        from app.actions.registry import ACTION_REGISTRY
        from app.tasks.action_orchestrator import _create_host_runs, _precheck_host_ids

        key = await create_ssh_key(db)
        made = [await create_host(db, ssh_key_id=key.id) for _ in range(hosts)]
        run = ActionRun(
            action_key=action_key,
            action_version="1",
            host_id=None,
            parameters=kw.pop("parameters", {}),
            parallelism=1,
            status="running",
            snapshot_enabled=kw.pop("snapshot_enabled", True),
        )
        db.add(run)
        await db.flush()
        host_run_ids = await _create_host_runs(db, run.id, [h.id for h in made])
        action = ACTION_REGISTRY[action_key]
        return made, await _precheck_host_ids(db, run, action, host_run_ids)

    async def test_a_destructive_fan_out_is_checked_as_a_run(self, db):
        made, ids = await self._run(db, hosts=3)
        assert ids == [h.id for h in made]

    async def test_one_host_checks_itself(self, db):
        _, ids = await self._run(db, hosts=1)
        assert ids == []

    async def test_a_dry_run_or_snapshots_off_is_not_checked(self, db):
        from app.actions.validation import DRY_RUN_PARAM

        _, dry = await self._run(db, hosts=2, parameters={DRY_RUN_PARAM: True})
        _, off = await self._run(db, hosts=2, snapshot_enabled=False)
        assert dry == [] and off == []

    async def test_a_non_destructive_action_is_not_checked(self, db):
        with _not_destructive("linux-upgrade"):
            _, ids = await self._run(db, hosts=2)
        assert ids == []

    async def test_the_orchestrator_checks_before_it_sends_any_host(self):
        import app.tasks.action_orchestrator as orch

        order: list[str] = []
        started = orch._StartedRun(
            host_run_ids=[1, 2],
            per_host_task=orch._DEFAULT_PER_HOST_TASK,
            child_soft_limit=600,
            parallelism=1,
            precheck_host_ids=[10, 20],
            precheck_ttl=900,
        )

        async def check(run_id, host_ids, ttl, _r):
            order.append(f"precheck {run_id} {host_ids} {ttl}")

        async def drive(*_a, **_kw):
            order.append("drive")

        with (
            patch("app.tasks.run_gate_points.gate_action_run", new=AsyncMock(return_value=True)),
            patch.object(orch, "_settled_before_start", new=AsyncMock(return_value=False)),
            patch.object(orch, "_start_run", new=AsyncMock(return_value=started)),
            patch.object(orch, "_precheck_run", new=check),
            patch.object(orch, "_drive", new=drive),
            patch.object(orch, "_redis", return_value=_HashRedis()),
        ):
            await orch._run_action_async(5)
        assert order == ["precheck 5 [10, 20] 900", "drive"]

    async def test_a_failed_run_check_is_logged_and_the_hosts_check_themselves(self, caplog):
        import logging

        import app.tasks.action_orchestrator as orch

        r = _HashRedis()
        with (
            patch.object(precheck, "check_run", new=AsyncMock(side_effect=RuntimeError("boom"))),
            caplog.at_level(logging.ERROR, logger="app.tasks.action_orchestrator"),
        ):
            await orch._precheck_run(5, [1, 2], 900, r)
        assert r.hashes == {}
        assert any("run pre-check of action_run 5 failed" in rec.message for rec in caplog.records)


class TestUncheckedAcrossLists:
    def test_a_narrower_list_leaves_the_other_hosts_remembered(self):
        """A list of one user's hosts must not drop what an admin's list
        could not reach (it used to clear one set shared by everyone)."""
        import app.actions.snapshot_readiness as readiness

        readiness._remember(checked={1}, late={2, 3})
        readiness._remember(checked={3}, late=set())
        assert readiness._unchecked_before() == {2}

    def test_without_redis_the_process_remembers(self):
        import app.actions.snapshot_readiness as readiness

        with patch.object(readiness, "_redis", side_effect=ConnectionError("down")):
            readiness._remember(checked=set(), late={7})
            assert readiness._unchecked_before() == {7}
