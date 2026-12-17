"""S-013: what a playbook hands back with ``set_stats``, stored per host.

The event shape is the one ansible-runner emits: the ``playbook_on_stats``
event carries the ``set_stats`` data (``per_host`` false) as
``event_data["artifact_data"]``.
"""

from __future__ import annotations

import contextlib
import uuid
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import update

from app.ansible_runtime.run_stats import (
    MAX_RESULT_BYTES,
    bounded_results,
    own_results,
    run_level_results,
    run_stats,
)
from app.models.action_run import ActionHostRun, ActionRun
from app.tasks.action_group import _HostCtx, _route_runner_events_to_hosts
from app.tasks.action_host import _phase_b_playbook, _phase_g_persist
from tests.conftest import create_host
from tests.test_action_host_phases import _ctx, _spec


def _stats_event(artifact_data, *, failures=None) -> dict:
    return {
        "event": "playbook_on_stats",
        "event_data": {"failures": failures or {}, "dark": {}, "artifact_data": artifact_data},
    }


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def test_run_stats_reads_the_last_stats_event():
    events = [
        {"event": "runner_on_ok", "event_data": {"host": "a"}},
        _stats_event({"a": 1}),
    ]
    assert run_stats(events) == {"a": 1}
    assert run_stats([]) == {}
    assert run_stats(None) == {}
    assert run_stats([_stats_event(None)]) == {}
    assert run_stats([_stats_event(["not", "a", "dict"])]) == {}


def test_bounded_results():
    assert bounded_results({}) is None
    assert bounded_results(None) is None
    assert bounded_results("x") is None
    assert bounded_results({"a": 1, "b": [1, 2]}) == {"a": 1, "b": [1, 2]}
    big = {"blob": "x" * (MAX_RESULT_BYTES + 1)}
    marker = bounded_results(big)
    assert marker["_truncated"] is True
    assert marker["_bytes"] > MAX_RESULT_BYTES


def test_run_level_and_own_results_are_kept_apart():
    """PR-48: the run-level data once, each member only its own entry."""
    stats = {"summary": "ok", "per_host": {"node-1": {"x": 1}, "node-2": "junk"}}
    assert run_level_results(stats) == {"summary": "ok"}
    assert own_results(stats, "node-1") == {"x": 1}
    assert own_results(stats, "node-2") is None
    assert own_results(stats, "node-3") is None
    assert run_level_results({"per_host": {"node-1": {"x": 1}}}) is None


# ---------------------------------------------------------------------------
# group dispatch
# ---------------------------------------------------------------------------


def _ctxs(*names: str) -> list[_HostCtx]:
    return [_HostCtx(host_id=i, host_run_id=100 + i, inv_name=n) for i, n in enumerate(names)]


def test_group_run_level_data_is_kept_once():
    events = iter(  # a generator, as runner.events may be
        [
            {"event": "runner_on_ok", "event_data": {"host": "node-1"}},
            {"event": "runner_on_ok", "event_data": {"host": "node-2"}},
            _stats_event({"summary": "ok", "per_host": {"node-1": {"x": 1}}}),
        ]
    )
    outcomes = _route_runner_events_to_hosts(_ctxs("node-1", "node-2"), events, "successful", 0)
    assert outcomes.run_results == {"summary": "ok"}
    assert outcomes.results == {100: {"x": 1}, 101: None}


def test_group_without_stats_stores_nothing():
    outcomes = _route_runner_events_to_hosts(
        _ctxs("a"), [{"event": "runner_on_ok", "event_data": {"host": "a"}}], "successful", 0
    )
    assert outcomes.results == {100: None}
    assert outcomes.run_results is None


def test_a_failed_member_keeps_what_was_set():
    events = [
        {"event": "runner_on_failed", "event_data": {"host": "a", "res": {"msg": "boom"}}},
        _stats_event({"step": "download"}, failures={"a": 1}),
    ]
    outcomes = _route_runner_events_to_hosts(_ctxs("a"), events, "failed", 2)
    assert outcomes.succeeded[100] is False
    assert outcomes.run_results == {"step": "download"}
    assert outcomes.results[100] is None


# ---------------------------------------------------------------------------
# per-host executor and the API
# ---------------------------------------------------------------------------


def _fake_runner(events, status="successful", rc=0):
    return SimpleNamespace(stdout="ok\n", status=status, rc=rc, events=events)


@pytest.mark.parametrize(
    ("events", "expected"),
    [
        ([_stats_event({"a": 1})], {"a": 1}),
        ([_stats_event({})], None),
        ([], None),
        ([_stats_event({"blob": "x" * (MAX_RESULT_BYTES + 10)})], "truncated"),
    ],
)
def test_phase_b_reads_the_stats(events, expected):
    ctx = _ctx()
    with patch("app.ansible_runtime.runner.run_ansible", return_value=_fake_runner(events)):
        result = _phase_b_playbook(ctx, _spec(), "{}", None, 60)
    if expected == "truncated":
        assert result.results["_truncated"] is True
    else:
        assert result.results == expected
    assert ctx.results == result.results


def test_phase_b_keeps_stats_of_a_failed_playbook():
    ctx = _ctx()
    runner = _fake_runner([_stats_event({"step": 2})], status="failed", rc=2)
    with patch("app.ansible_runtime.runner.run_ansible", return_value=runner):
        result = _phase_b_playbook(ctx, _spec(), "{}", None, 60)
    assert result.success is False
    assert result.results == {"step": 2}


@pytest.mark.integration
@pytest.mark.usefixtures("sample_pack")
async def test_results_are_stored_and_returned_by_the_run_api(db, superuser_client, monkeypatch):
    host = await create_host(db, hostname=f"r-{uuid.uuid4().hex[:6]}")
    run = ActionRun(
        action_key="report-stats",
        action_version="1.0",
        host_id=host.id,
        target_kind="host",
        target_label=host.hostname,
        parameters={},
        parallelism=1,
        status="running",
    )
    db.add(run)
    await db.flush()
    with_results = ActionHostRun(action_run_id=run.id, host_id=host.id, status="running")
    db.add(with_results)
    await db.flush()
    run_id, host_run_id, host_id = run.id, with_results.id, host.id

    @contextlib.asynccontextmanager
    async def _fake_task_session():
        yield db

    monkeypatch.setattr("app.db.task_session", _fake_task_session)
    monkeypatch.setattr(db, "commit", db.flush)

    ctx = _ctx()
    ctx.action_run_id, ctx.host_run_id = run_id, host_run_id
    ctx.results = {"packages_upgraded": 3, "reboot_required": False}
    spec = _spec(host_id=host_id, destructive=False)
    await _phase_g_persist(ctx, spec, success=True, exit_code=0, error_msg=None, dry_run=False)
    # Served once the run has ended (see the next test).
    await db.execute(update(ActionRun).where(ActionRun.id == run_id).values(status="succeeded"))

    body = (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()
    assert body["host_runs"][0]["results"] == {"packages_upgraded": 3, "reboot_required": False}

    ctx.results = None
    await _phase_g_persist(ctx, spec, success=True, exit_code=0, error_msg=None, dry_run=False)
    db.expire_all()
    body = (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()
    assert body["host_runs"][0]["results"] is None


async def test_a_running_run_is_polled_without_its_results(db, superuser_client):
    """The run page polls a running run every few seconds: results (up to
    64 KiB a host) come with it once it has ended."""
    host = await create_host(db, hostname=f"p-{uuid.uuid4().hex[:6]}")
    run = ActionRun(
        action_key="report-stats",
        action_version="1.0",
        host_id=host.id,
        target_kind="host",
        target_label=host.hostname,
        parameters={},
        parallelism=1,
        status="running",
    )
    db.add(run)
    await db.flush()
    db.add(
        ActionHostRun(action_run_id=run.id, host_id=host.id, status="succeeded", results={"n": 1})
    )
    await db.flush()
    run_id = run.id

    body = (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()
    assert body["host_runs"][0]["results"] is None

    run.status = "succeeded"
    await db.flush()
    body = (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()
    assert body["host_runs"][0]["results"] == {"n": 1}


async def test_a_group_runs_own_results_are_on_the_run(db, superuser_client):
    """PR-48: served on the run once it has ended, null in lists."""
    host = await create_host(db, hostname=f"g-{uuid.uuid4().hex[:6]}")
    run = ActionRun(
        action_key="report-stats",
        action_version="1.0",
        host_id=None,
        target_kind="group",
        target_label="g",
        parameters={},
        parallelism=1,
        status="running",
        results={"summary": "ok"},
    )
    db.add(run)
    await db.flush()
    db.add(ActionHostRun(action_run_id=run.id, host_id=host.id, status="succeeded"))
    await db.flush()
    run_id = run.id

    assert (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()["results"] is None
    run.status = "succeeded"
    await db.flush()
    body = (await superuser_client.get(f"/api/actions/runs/{run_id}")).json()
    assert body["results"] == {"summary": "ok"}
    listed = (await superuser_client.get("/api/actions/runs?limit=100")).json()
    assert [r["results"] for r in listed if r["id"] == run_id] == [None]
