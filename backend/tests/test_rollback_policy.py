# ruff: noqa: F811 - the fixtures imported from test_action_quiesce are requested by name
"""Rollback policy: stateful hosts and rollback_mode (C-004).

A failed destructive run reverts a host only when its mode is ``auto``.
``confirm`` keeps the snapshot and waits for a person; ``never`` keeps it.
A stateful host defaults to ``confirm``, relaxed to ``auto`` for a run that
quiesced it. A quiesced host awaiting confirmation stays closed (D-54).

Reuses the timeline harness of ``test_action_quiesce.py``: ``run_ansible``
and Proxmox are fakes that record, in order, what ran.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.actions.rollback_policy import effective_rollback_mode, rollback_policy
from app.models.action_run import ActionHostRun, ActionRun
from app.models.audit_log import AuditLog
from app.models.host import Host, RollbackMode
from tests.conftest import create_group, create_host, create_ssh_key
from tests.test_action_quiesce import (  # noqa: F401 - fixtures used by name
    _map_vm,
    _seed_proxmox_node,
    bypass_preflight,
    fake_proxmox,
    fake_redis,
    patch_task_session,
    released,
    timeline,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sample_pack")]


# ---------------------------------------------------------------------------
# The policy itself
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stateful", "mode", "quiesced", "expected", "source"),
    [
        (False, None, False, "auto", "default"),
        (True, None, False, "confirm", "stateful default"),
        (True, None, True, "auto", "quiesced"),
        (True, "confirm", True, "confirm", "stored"),
        (True, "never", True, "never", "stored"),
        (False, "never", False, "never", "stored"),
        (True, "auto", False, "auto", "stored"),
        (False, "bogus", False, "auto", "default"),
    ],
)
def test_the_policy_table(stateful, mode, quiesced, expected, source):
    policy = rollback_policy(stateful, mode, quiesced=quiesced)
    assert policy.mode.value == expected
    assert policy.source == source


def test_an_unmarked_host_rolls_back_automatically():
    """The fleet-wide default must not change."""
    assert effective_rollback_mode(Host(hostname="x", ip_address="1.2.3.4")) is RollbackMode.auto


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


async def _host_run(db, *, action="linux-upgrade", stateful=False, mode=None, vmid=921):
    key = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=key.id, hostname=f"policy-{vmid}")
    host.stateful = stateful
    host.rollback_mode = mode
    await _map_vm(db, host.id, await _seed_proxmox_node(db), vmid=vmid)
    run = ActionRun(
        action_key=action,
        action_version="1.0",
        host_id=host.id,
        parameters={},
        parallelism=1,
        status="queued",
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(action_run_id=run.id, host_id=host.id, hostname=host.hostname)
    db.add(hr)
    await db.commit()
    return run.id, hr.id, host


async def _run(run_id, hr_id):
    from app.tasks.action_host import _run_action_host_async

    await _run_action_host_async(run_id, hr_id)


async def _row(db, hr_id) -> ActionHostRun:
    row = (await db.execute(select(ActionHostRun).where(ActionHostRun.id == hr_id))).scalar_one()
    await db.refresh(row)
    return row


# ---------------------------------------------------------------------------
# Per-host executor
# ---------------------------------------------------------------------------


async def test_a_stateful_host_waits_for_confirmation(db, timeline, fake_proxmox):
    run_id, hr_id, host = await _host_run(db, stateful=True)
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    assert "rollback" not in timeline.names()
    assert "snapshot_deleted" not in timeline.names(), "the snapshot is the recovery point"
    hr = await _row(db, hr_id)
    assert hr.status == "failed"
    assert hr.rollback_state == "awaiting_confirmation"
    assert hr.snapshot_name is not None
    assert f"[rollback] not run: {host.hostname} has rollback_mode=confirm" in hr.output
    assert "confirm or decline it on the run page" in hr.error_message


async def test_never_keeps_the_snapshot_and_cannot_be_confirmed(
    db, timeline, fake_proxmox, superuser_client
):
    run_id, hr_id, host = await _host_run(db, mode="never", vmid=922)
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    assert "rollback" not in timeline.names()
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "kept"
    assert "restore snapshot" in hr.error_message
    resp = await superuser_client.post(f"/api/actions/runs/{run_id}/host-runs/{hr_id}/rollback")
    assert resp.status_code == 409


async def test_auto_on_a_stateful_host_reverts_as_before(db, timeline, fake_proxmox):
    run_id, hr_id, _ = await _host_run(db, stateful=True, mode="auto", vmid=923)
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    assert "rollback" in timeline.names()
    assert (await _row(db, hr_id)).rollback_state == "rolled_back"


async def test_a_quiesced_stateful_host_rolls_back_automatically(db, timeline, fake_proxmox):
    run_id, hr_id, _ = await _host_run(db, action="stateful-upgrade", stateful=True, vmid=924)
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    assert timeline.names() == [
        "quiesce",
        "snapshot",
        "playbook",
        "rollback",
        "unquiesce",
        "snapshot_deleted",
    ]
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "rolled_back"
    assert "the run quiesced it" in hr.output


async def test_a_quiesced_host_with_a_stored_confirm_stays_closed(db, timeline, fake_proxmox):
    run_id, hr_id, _ = await _host_run(
        db, action="stateful-upgrade", stateful=True, mode="confirm", vmid=925
    )
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    assert timeline.names() == ["quiesce", "snapshot", "playbook"], "no rollback, no reopen"
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "awaiting_confirmation"
    assert hr.unquiesce_owed is True
    assert "host stays closed until the rollback is confirmed or declined" in hr.output


# ---------------------------------------------------------------------------
# Confirm and decline
# ---------------------------------------------------------------------------


async def _confirm(client, run_id, hr_id):
    with patch("app.tasks.celery_app.send_task") as send:
        resp = await client.post(f"/api/actions/runs/{run_id}/host-runs/{hr_id}/rollback")
    return resp, send


async def test_confirming_reverts_then_reopens_with_rolled_back(
    db, timeline, fake_proxmox, superuser_client, released
):
    from app.tasks.action_rollback import _finish

    run_id, hr_id, host = await _host_run(
        db, action="stateful-upgrade", stateful=True, mode="confirm", vmid=926
    )
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)
    released.reset_mock()

    resp, send = await _confirm(superuser_client, run_id, hr_id)
    assert resp.status_code == 202, resp.text
    send.assert_called_once()
    name, user_id = send.call_args.args[0], send.call_args.kwargs["args"][1]
    assert name == "app.tasks.action_rollback.run_confirmed_rollback"
    assert send.call_args.kwargs["args"][0] == hr_id
    assert (await _row(db, hr_id)).rollback_state == "rolling_back"

    again, _ = await _confirm(superuser_client, run_id, hr_id)
    assert again.status_code == 409, "a second confirm is refused"

    await _finish(hr_id, revert=True, user_id=user_id)

    assert timeline.names()[-3:] == ["rollback", "unquiesce", "snapshot_deleted"]
    assert timeline.calls("unquiesce")[-1][1]["unbork_run_outcome"] == "rolled_back"
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "rolled_back"
    assert hr.unquiesce_owed is False
    assert "[rollback] confirmed" in hr.output
    released.assert_awaited()
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "action_rollback_confirmed"))
    ).scalar_one()
    assert audit.after_state["host_run_id"] == hr_id
    record = (
        await db.execute(select(AuditLog).where(AuditLog.action == "action_rollback"))
    ).scalar_one()
    assert record.user_id == user_id == audit.user_id
    assert record.after_state["trigger"] == "confirmed"
    assert record.after_state["succeeded"] is True


async def test_declining_reopens_with_failed_and_keeps_the_snapshot(
    db, timeline, fake_proxmox, superuser_client
):
    from app.tasks.action_rollback import _finish

    run_id, hr_id, _ = await _host_run(
        db, action="stateful-upgrade", stateful=True, mode="confirm", vmid=927
    )
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)

    with patch("app.tasks.celery_app.send_task") as send:
        resp = await superuser_client.delete(
            f"/api/actions/runs/{run_id}/host-runs/{hr_id}/rollback"
        )
    assert resp.status_code == 200, resp.text
    send.assert_called_once_with("app.tasks.action_rollback.run_declined_rollback", args=[hr_id])

    await _finish(hr_id, revert=False)
    assert "rollback" not in timeline.names()
    assert "snapshot_deleted" not in timeline.names()
    assert timeline.calls("unquiesce")[-1][1]["unbork_run_outcome"] == "failed"
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "declined"
    assert hr.unquiesce_owed is False


async def test_confirming_a_busy_host_is_refused(db, timeline, fake_proxmox, superuser_client):
    from app.models.sync_job import JobStatus, SyncJob

    run_id, hr_id, host = await _host_run(db, stateful=True, vmid=928)
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)
    db.add(SyncJob(host_id=host.id, status=JobStatus.running))
    await db.commit()

    resp, send = await _confirm(superuser_client, run_id, hr_id)
    assert resp.status_code == 409
    assert "Waiting for sync" in resp.json()["detail"]
    send.assert_not_called()
    assert (await _row(db, hr_id)).rollback_state == "awaiting_confirmation"


async def test_a_rolling_back_host_run_holds_the_host(db):
    from app.tasks.host_lock import check_host_busy, check_hosts_busy

    host = await create_host(db, hostname="held-by-rollback")
    run = ActionRun(
        action_key="linux-upgrade", action_version="1", host_id=host.id, status="failed"
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(
        action_run_id=run.id, host_id=host.id, status="failed", rollback_state="rolling_back"
    )
    db.add(hr)
    await db.flush()

    blocker = await check_host_busy(db, host.id)
    assert (blocker.kind, blocker.id) == ("action_rollback", hr.id)
    assert (await check_hosts_busy(db, [host.id])).kind == "action_rollback"


# ---------------------------------------------------------------------------
# Group executor
# ---------------------------------------------------------------------------


async def test_in_a_group_only_the_auto_member_is_reverted(db, timeline, fake_proxmox):
    from app.tasks.action_group import _run_action_group_async

    key = await create_ssh_key(db)
    group = await create_group(db)
    node_id = await _seed_proxmox_node(db)
    auto = await create_host(db, hostname="g-auto", ssh_key_id=key.id, group_ids=[group.id])
    conf = await create_host(db, hostname="g-confirm", ssh_key_id=key.id, group_ids=[group.id])
    conf.rollback_mode = "confirm"
    await _map_vm(db, auto.id, node_id, vmid=931)
    await _map_vm(db, conf.id, node_id, vmid=932)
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
    timeline.behaviour["playbook"] = "fail"

    await _run_action_group_async(run.id)

    assert timeline.calls("rollback") == [("rollback", 931)]
    rows = {
        r.hostname: r
        for r in (
            await db.execute(select(ActionHostRun).where(ActionHostRun.action_run_id == run.id))
        )
        .scalars()
        .all()
    }
    assert rows["g-auto"].rollback_state == "rolled_back"
    assert rows["g-confirm"].rollback_state == "awaiting_confirmation"
    assert "[rollback] not run: g-confirm" in rows["g-confirm"].output
    assert ("snapshot_deleted", 932) not in timeline.entries


# ---------------------------------------------------------------------------
# Reaper, API and audit
# ---------------------------------------------------------------------------


async def test_the_reaper_keeps_a_snapshot_awaiting_confirmation(db):
    from app.workflows import snapshot_cleanup

    host = await create_host(db, hostname="reaper-held")
    run = ActionRun(
        action_key="linux-upgrade", action_version="1", host_id=host.id, status="failed"
    )
    db.add(run)
    await db.flush()
    name = f"unbork-{run.id}-1000000000"
    db.add(
        ActionHostRun(
            action_run_id=run.id,
            host_id=host.id,
            status="failed",
            snapshot_name=name,
            rollback_state="awaiting_confirmation",
        )
    )
    await db.flush()

    class _Pve:
        def __init__(self, *a, **kw):
            pass

        async def list_nodes(self):
            return [{"node": "pve"}]

        async def list_vms(self, node):  # noqa: ARG002
            return [{"vmid": 1}]

        async def list_containers(self, node):  # noqa: ARG002
            return []

        async def _request(self, method, path):  # noqa: ARG002
            return [{"name": name}]

    await _seed_proxmox_node(db)
    with patch.object(snapshot_cleanup, "ProxmoxClient", _Pve):
        orphans = await snapshot_cleanup.find_orphaned_snapshots(db, max_age_hours=0)
    assert name not in [o["snapshot_name"] for o in orphans]


async def test_the_api_sets_and_clears_the_policy_with_one_audit_row(superuser_client, db):
    host = await create_host(db, hostname="policy-api")
    await db.commit()

    resp = await superuser_client.put(
        f"/api/hosts/{host.id}", json={"stateful": True, "rollback_mode": "never"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["stateful"], body["rollback_mode"], body["effective_rollback_mode"]) == (
        True,
        "never",
        "never",
    )

    resp = await superuser_client.put(f"/api/hosts/{host.id}", json={"rollback_mode": "default"})
    assert resp.status_code == 200
    assert resp.json()["rollback_mode"] is None
    assert resp.json()["effective_rollback_mode"] == "confirm"

    rows = (
        (
            await db.execute(
                select(AuditLog)
                .where(
                    AuditLog.entity_id == host.id,
                    AuditLog.action == "host_rollback_policy_changed",
                )
                .order_by(AuditLog.id)
            )
        )
        .scalars()
        .all()
    )
    assert len(rows) == 2
    assert rows[0].before_state == {
        "hostname": "policy-api",
        "stateful": False,
        "rollback_mode": None,
    }
    assert rows[0].after_state == {
        "hostname": "policy-api",
        "stateful": True,
        "rollback_mode": "never",
    }
    assert (
        await db.execute(
            select(AuditLog).where(AuditLog.entity_id == host.id, AuditLog.action == "host_updated")
        )
    ).first() is None


async def test_the_host_list_carries_the_policy(superuser_client, db):
    """The hosts page shows the stateful tag from /api/hosts/summary."""
    host = await create_host(db, hostname="policy-list")
    host.stateful = True
    await db.commit()

    rows = (await superuser_client.get("/api/hosts/summary")).json()
    row = next(r for r in rows if r["id"] == host.id)
    assert (row["stateful"], row["rollback_mode"], row["effective_rollback_mode"]) == (
        True,
        None,
        "confirm",
    )


# ---------------------------------------------------------------------------
# Stage 4 review: decisions race, and a rollback whose worker died
# ---------------------------------------------------------------------------


async def _awaiting(db, hostname: str):
    host = await create_host(db, hostname=hostname)
    run = ActionRun(
        action_key="linux-upgrade", action_version="1", host_id=host.id, status="failed"
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(
        action_run_id=run.id,
        host_id=host.id,
        hostname=hostname,
        status="failed",
        snapshot_name="unbork-x",
        rollback_state="awaiting_confirmation",
    )
    db.add(hr)
    await db.commit()
    return run, hr, host


@pytest.mark.parametrize("first", ["declined", "rolling_back"])
async def test_a_second_decision_on_a_stale_read_is_refused(db, first):
    """Confirm and decline both read the row first. The one that writes
    second must not overwrite the first, whatever it read."""
    from fastapi import HTTPException
    from sqlalchemy import update

    from app.api.actions import _take_rollback_decision

    _run_, hr, _host = await _awaiting(db, f"race-{first}")
    await db.execute(
        update(ActionHostRun)
        .where(ActionHostRun.id == hr.id)
        .values(rollback_state=first)
        .execution_options(synchronize_session=False)
    )
    # hr still says awaiting_confirmation, as a request that read it earlier would.
    assert hr.rollback_state == "awaiting_confirmation"
    other = "rolling_back" if first == "declined" else "declined"
    with pytest.raises(HTTPException) as err:
        await _take_rollback_decision(db, hr, other)
    assert err.value.status_code == 409


async def test_confirming_stamps_when_the_rollback_started(db, superuser_client):
    run, hr, _host = await _awaiting(db, "stamped")
    resp, send = await _confirm(superuser_client, run.id, hr.id)
    assert resp.status_code == 202
    send.assert_called_once()
    row = await _row(db, hr.id)
    assert row.rollback_state == "rolling_back"
    assert row.rollback_started_at is not None
    again, send2 = await _confirm(superuser_client, run.id, hr.id)
    assert again.status_code == 409
    send2.assert_not_called()


async def test_the_sweeper_frees_a_host_whose_rollback_never_finished(db):
    from contextlib import asynccontextmanager
    from datetime import UTC, datetime, timedelta

    from app.tasks.action_sweeper import ROLLBACK_DEADLINE_SECONDS, _sweep_stale_rollbacks
    from app.tasks.host_lock import check_host_busy

    _run_, stale, host = await _awaiting(db, "rollback-died")
    _run2, fresh, host2 = await _awaiting(db, "rollback-running")
    now = datetime.now(UTC)
    stale.rollback_state = fresh.rollback_state = "rolling_back"
    stale.rollback_started_at = now - timedelta(seconds=ROLLBACK_DEADLINE_SECONDS + 60)
    fresh.rollback_started_at = now - timedelta(seconds=60)
    await db.commit()
    assert await check_host_busy(db, host.id) is not None

    @asynccontextmanager
    async def shared():
        yield db

    with (
        patch("app.tasks.action_sweeper.task_session", new=shared),
        patch("app.tasks.action_sweeper._release_hosts", return_value=[]) as release,
    ):
        swept, _ = await _sweep_stale_rollbacks(now)

    assert swept == [stale.id]
    release.assert_called_once_with([host.id], exclude_action_run_id=None)
    assert (await _row(db, stale.id)).rollback_state == "rollback_failed"
    assert "did not finish" in (await _row(db, stale.id)).output
    assert (await _row(db, fresh.id)).rollback_state == "rolling_back"
    assert await check_host_busy(db, host.id) is None
    assert await check_host_busy(db, host2.id) is not None


async def test_confirming_on_a_protected_host_is_refused(db, superuser_client):
    """D-56 (b): reverting the VM writes to it, so protection refuses it."""
    run, hr, host = await _awaiting(db, "protected-confirm")
    host.protected = True
    await db.commit()

    resp, send = await _confirm(superuser_client, run.id, hr.id)
    assert resp.status_code == 409
    assert resp.json()["detail"]["code"] == "host_protected"
    assert "rollback reverts the whole VM" in resp.json()["detail"]["message"]
    send.assert_not_called()
    assert (await _row(db, hr.id)).rollback_state == "awaiting_confirmation"

    declined = await superuser_client.delete(
        f"/api/actions/runs/{run.id}/host-runs/{hr.id}/rollback"
    )
    assert declined.status_code == 200, "declining stays possible"


async def test_a_host_protected_after_the_confirm_is_not_reverted(
    db, timeline, fake_proxmox, superuser_client
):
    from app.tasks.action_rollback import _finish

    run_id, hr_id, host = await _host_run(
        db, action="stateful-upgrade", stateful=True, mode="confirm", vmid=929
    )
    timeline.behaviour["playbook"] = "fail"
    await _run(run_id, hr_id)
    resp, send = await _confirm(superuser_client, run_id, hr_id)
    assert resp.status_code == 202, resp.text

    host.protected = True
    await db.commit()
    await _finish(hr_id, revert=True, user_id=send.call_args.kwargs["args"][1])

    assert "rollback" not in timeline.names()
    hr = await _row(db, hr_id)
    assert hr.rollback_state == "rollback_failed"
    assert "[rollback] refused: Host is protected" in hr.output


# ---------------------------------------------------------------------------
# C-067 (D-56 (a)): a confirmed rollback asks the run gate
# ---------------------------------------------------------------------------


@pytest.fixture
def gates():
    from app.run_gate import reset_run_gate

    reset_run_gate()
    yield
    reset_run_gate()


async def test_a_gate_that_refuses_a_rollback_stops_the_confirm(db, superuser_client, gates):
    from app.run_gate import ALLOW, refuse, register_run_gate

    asked = []

    async def gate(_db, req):
        asked.append(req)
        return refuse("change freeze until Monday") if req.kind == "rollback" else ALLOW

    register_run_gate(gate)
    run, hr, host = await _awaiting(db, "gated-confirm")
    run_id = run.id

    resp, send = await _confirm(superuser_client, run.id, hr.id)
    assert resp.status_code == 409
    assert resp.json()["detail"] == "Refused: change freeze until Monday"
    send.assert_not_called()
    assert (await _row(db, hr.id)).rollback_state == "awaiting_confirmation"
    (req,) = asked
    assert (req.kind, req.host_ids, req.action_run_id, req.action_host_run_id) == (
        "rollback",
        (host.id,),
        run.id,
        hr.id,
    )
    assert req.action_key == "linux-upgrade"
    hr_id = hr.id
    audit = await _gate_audit(db, run_id)
    assert [(a.action, a.after_state["reason"]) for a in audit] == [
        ("action_rollback.gate_refuse", "change freeze until Monday")
    ]

    declined = await superuser_client.delete(
        f"/api/actions/runs/{run_id}/host-runs/{hr_id}/rollback"
    )
    assert declined.status_code == 200, "declining writes nothing and is never asked"
    assert len(asked) == 1


async def test_a_gate_that_defers_a_rollback_holds_nothing(db, superuser_client, gates):
    from datetime import UTC, datetime

    from app.run_gate import defer, register_run_gate

    when = datetime(2030, 1, 6, 6, 0, tzinfo=UTC)

    async def gate(_db, _req):
        return defer("outside the maintenance window", when)

    register_run_gate(gate)
    run, hr, _host = await _awaiting(db, "deferred-confirm")
    run_id = run.id

    resp, send = await _confirm(superuser_client, run.id, hr.id)
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail.startswith("Deferred: outside the maintenance window")
    assert when.isoformat() in detail
    send.assert_not_called()
    row = await _row(db, hr.id)
    assert row.rollback_state == "awaiting_confirmation"
    assert row.rollback_started_at is None
    (audit,) = await _gate_audit(db, run_id)
    assert audit.action == "action_rollback.gate_defer"
    assert audit.after_state["retry_at"] == when.isoformat()


async def _gate_audit(db, run_id):
    from sqlalchemy import select

    from app.models.audit_log import AuditLog

    db.expire_all()
    return (
        (
            await db.execute(
                select(AuditLog).where(
                    AuditLog.entity_id == run_id, AuditLog.action.like("action_rollback.gate_%")
                )
            )
        )
        .scalars()
        .all()
    )


async def test_a_gate_that_allows_a_rollback_changes_nothing(db, superuser_client, gates):
    from app.run_gate import ALLOW, register_run_gate

    async def gate(_db, _req):
        return ALLOW

    register_run_gate(gate)
    run, hr, _host = await _awaiting(db, "allowed-confirm")
    resp, send = await _confirm(superuser_client, run.id, hr.id)
    assert resp.status_code == 202, resp.text
    send.assert_called_once()
    assert (await _row(db, hr.id)).rollback_state == "rolling_back"
