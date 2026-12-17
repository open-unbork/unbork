"""The merged run stream behind Operations → Runs (C-077)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.models.action_run import ActionRun
from app.models.sync_job import JobStatus, SyncJob
from tests.conftest import create_host

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _run(host_id, minutes, *, key="linux-upgrade", status="succeeded", scheduled=None):
    return ActionRun(
        action_key=key,
        action_version="1",
        host_id=host_id,
        parameters={},
        parallelism=1,
        status=status,
        target_kind="host",
        target_label="h",
        scheduled_action_id=scheduled,
        created_at=T0 + timedelta(minutes=minutes),
    )


def _job(host_id, minutes, status=JobStatus.success):
    return SyncJob(
        host_id=host_id,
        status=status,
        module_type="bulk",
        ansible_output="x" * 5000,
        created_at=T0 + timedelta(minutes=minutes),
    )


@pytest.fixture
async def stream(db):
    host = await create_host(db, hostname=f"stream-{uuid.uuid4().hex[:6]}")
    db.add_all(
        [
            _job(host.id, 1),
            _run(host.id, 2),
            _job(host.id, 3, JobStatus.failed),
            _run(host.id, 4, key="_builtin.drift_check", status="partial"),
            _run(host.id, 5, key="_builtin.collect_state", status="skipped"),
            _job(host.id, 6, JobStatus.pending),
            _run(host.id, 7, status="some_new_status"),
        ]
    )
    await db.flush()
    return host


async def _get(client, **params):
    resp = await client.get("/api/activity/runs", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _order(page):
    rows = [("job", j["id"], j["created_at"]) for j in page["jobs"]]
    rows += [("run", r["id"], r["created_at"]) for r in page["runs"]]
    return [src for src, _, _ in sorted(rows, key=lambda r: r[2], reverse=True)]


async def test_newest_first_across_both_lists(superuser_client, stream):
    page = await _get(superuser_client, limit=3)
    assert page["total"] == 7
    assert _order(page) == ["run", "job", "run"]  # minutes 7, 6, 5
    nxt = await _get(superuser_client, limit=3, offset=3)
    assert _order(nxt) == ["run", "job", "run"]  # 4, 3, 2
    last = await _get(superuser_client, limit=3, offset=6)
    assert _order(last) == ["job"]


async def test_no_transcripts_and_only_the_pages_hostnames(superuser_client, stream):
    page = await _get(superuser_client, limit=50)
    assert page["jobs"] and all(j["ansible_output"] is None for j in page["jobs"])
    assert page["hostnames"] == {str(stream.id): stream.hostname}


async def test_counts_and_filters_use_the_browsers_words(superuser_client, stream):
    page = await _get(superuser_client)
    assert page["kinds"] == {"apply": 3, "action": 2, "drift": 1, "collect": 1}
    # partial is failed, skipped is cancelled, pending and any unknown word are queued.
    assert page["statuses"] == {"ok": 2, "failed": 2, "cancelled": 1, "queued": 2}

    failed = await _get(superuser_client, status="failed")
    assert failed["total"] == 2
    assert {j["status"] for j in failed["jobs"]} == {"failed"}
    assert {r["status"] for r in failed["runs"]} == {"partial"}
    # Each filter's counts are under the other filter.
    assert failed["kinds"] == {"apply": 1, "drift": 1}
    assert failed["statuses"]["ok"] == 2

    queued = await _get(superuser_client, status="queued")
    assert {r["status"] for r in queued["runs"]} == {"some_new_status"}
    assert [j["status"] for j in queued["jobs"]] == ["pending"]

    apply = await _get(superuser_client, kind="apply")
    assert apply["total"] == 3 and apply["runs"] == []
    drift = await _get(superuser_client, kind="drift")
    assert drift["jobs"] == []
    assert [r["action_key"] for r in drift["runs"]] == ["_builtin.drift_check"]


async def test_bounds(superuser_client, stream):
    assert (await superuser_client.get("/api/activity/runs?limit=201")).status_code == 422
    assert (await superuser_client.get("/api/activity/runs?offset=10001")).status_code == 422
    assert (await superuser_client.get("/api/activity/runs?kind=bogus")).status_code == 422


async def test_the_sync_job_list_can_leave_the_transcript_out(superuser_client, stream):
    full = (await superuser_client.get(f"/api/sync/jobs?host_id={stream.id}")).json()
    light = (await superuser_client.get(f"/api/sync/jobs?host_id={stream.id}&output=false")).json()
    assert len(full) == len(light) == 3
    assert all(j["ansible_output"] for j in full)
    assert all(j["ansible_output"] is None for j in light)
    assert [j["id"] for j in full] == [j["id"] for j in light]
