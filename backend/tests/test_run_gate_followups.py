"""C-066: the run gate outside the lock, cheap holds, asked again after a wait.

* PR-22: no gate is asked while a host's advisory lock is held, and a gate
  that does not answer in time refuses.
* PR-23: the retry task asks before it sends; a row still held costs no
  Celery task, and a gate that names no time is backed off to 15 minutes.
* PR-25: a host run that waited for its host is asked again before it
  claims; a refusal stops it before the playbook.

PR-24 (a held schedule) is in ``test_run_gate_schedule.py``.
"""

# ruff: noqa: F811
from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import func, select, text, update

from app.models.action_run import ActionHostRun, ActionRun
from app.models.sync_job import JobStatus, SyncJob
from app.run_gate import (
    ALLOW,
    RunRequest,
    Verdict,
    check_run,
    defer,
    refuse,
    register_run_gate,
    reset_run_gate,
)
from tests.action_fixtures import (  # noqa: F401 - fixtures used by name
    bypass_preflight,
    fake_redis,
)
from tests.conftest import create_host, create_ssh_key

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _clean():
    reset_run_gate()
    yield
    reset_run_gate()


@pytest.fixture(autouse=True)
def sessions(db):
    @asynccontextmanager
    async def _fake():
        yield db

    with contextlib.ExitStack() as stack:
        stack.enter_context(patch("app.tasks.host_sync_orchestrator.task_session", new=_fake))
        stack.enter_context(patch("app.db.task_session", new=_fake))
        # One shared test session: the retry task must not ask concurrently.
        stack.enter_context(patch("app.tasks.run_gate_retry.CONCURRENCY", new=1))
        yield


@pytest.fixture
def sent():
    calls: list[int] = []
    rec = MagicMock(side_effect=lambda **kw: calls.append(kw["job_id"]))
    with (
        patch("app.tasks.host_sync_orchestrator.run_host_sync.delay", new=rec),
        patch("app.tasks.ca_cert_action.run_ca_cert_action.delay", new=rec),
    ):
        yield calls


class LockWatchingGate:
    """Answers ``verdict`` and records how many of the request's hosts its
    session held the advisory lock on when it was asked."""

    def __init__(self, verdict: Verdict = ALLOW):
        self.verdict = verdict
        self.locks_held: list[int] = []

    async def __call__(self, db, request: RunRequest) -> Verdict:
        held = 0
        for host_id in request.host_ids:
            held += int(
                await db.scalar(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                        "AND pid = pg_backend_pid() AND granted "
                        "AND classid = 0 AND objid = :h AND objsubid = 1"
                    ),
                    {"h": host_id},
                )
            )
        self.locks_held.append(held)
        return self.verdict


async def _job(db, host_id, module_type="firewall", **extra) -> int:
    job = SyncJob(host_id=host_id, status="pending", module_type=module_type, **extra)
    db.add(job)
    await db.flush()
    await db.commit()
    return job.id


async def _fresh(db, model, row_id):
    db.expire_all()
    return (await db.execute(select(model).where(model.id == row_id))).scalar_one()


# ---------------------------------------------------------------------------
# PR-22
# ---------------------------------------------------------------------------


class TestOutsideTheLock:
    @pytest.mark.parametrize("verdict", [ALLOW, refuse("no"), defer("later")])
    async def test_a_sync_claim_asks_before_it_locks(self, db, sent, verdict):
        from app.tasks.host_sync_orchestrator import _claim_or_defer

        gate = LockWatchingGate(verdict)
        register_run_gate(gate)
        host_id = (await create_host(db)).id
        job_id = await _job(db, host_id)

        claimed = await _claim_or_defer(db, job_id, host_id)

        assert claimed is verdict.allowed
        assert gate.locks_held == [0]
        await db.commit()

    async def test_a_ca_deploy_claim_asks_before_it_locks(self, db, sent):
        from app.ca_certs.actions import CA_CERT_MODULE_TYPE
        from app.tasks.ca_cert_action import _claim_or_defer

        gate = LockWatchingGate()
        register_run_gate(gate)
        host_id = (await create_host(db)).id
        job_id = await _job(db, host_id, module_type=CA_CERT_MODULE_TYPE)

        assert await _claim_or_defer(job_id, host_id) is True
        assert gate.locks_held == [0]

    async def test_the_claim_still_checks_the_host_after_the_gate(self, db, sent):
        """A verdict given before the lock stands, but the host is checked
        again under it: an op that started meanwhile still wins."""
        from app.tasks.host_sync_orchestrator import _claim_or_defer

        host_id = (await create_host(db)).id
        job_id = await _job(db, host_id)

        async def busy_making_gate(db_, request):
            db_.add(SyncJob(host_id=host_id, status="running", module_type="service"))
            await db_.flush()
            return ALLOW

        register_run_gate(busy_making_gate)
        assert await _claim_or_defer(db, job_id, host_id) is False
        assert (await _fresh(db, SyncJob, job_id)).status == JobStatus.pending

    async def test_a_gate_that_does_not_answer_in_time_refuses(self, db):
        async def slow(db_, request):
            await asyncio.sleep(5)
            return ALLOW

        register_run_gate(slow)
        with patch("app.run_gate.gate_timeout_seconds", return_value=0.05):
            verdict = await check_run(db, RunRequest(kind="sync", host_ids=(1,)))
        assert (verdict.outcome, verdict.reason) == ("refuse", "run gate timed out")

    def test_the_timeout_is_a_setting(self):
        from app.run_gate import gate_timeout_seconds
        from app.settings_service import SETTING_DEFINITIONS

        assert SETTING_DEFINITIONS["run_gate.gate_timeout_seconds"]["default"] == 10
        assert gate_timeout_seconds() > 0


# ---------------------------------------------------------------------------
# PR-23
# ---------------------------------------------------------------------------


class TestCheapHolds:
    async def test_300_held_rows_cost_nothing_until_due(self, db, sent):
        from app.tasks.run_gate_retry import _retry_held_async

        calls: list[RunRequest] = []

        async def gate(db_, request):
            calls.append(request)
            return defer("freeze")

        register_run_gate(gate)
        from app.models.host import Host

        hosts = [
            Host(hostname=f"held-{i}.test", ip_address=f"10.9.{i // 250}.{i % 250 + 1}")
            for i in range(300)
        ]
        db.add_all(hosts)
        await db.flush()
        host_ids = [h.id for h in hosts]
        later = datetime.now(UTC) + timedelta(hours=6)
        db.add_all(
            [
                SyncJob(host_id=h, status="pending", module_type="firewall", gate_retry_at=later)
                for h in host_ids
            ]
        )
        await db.commit()

        assert await _retry_held_async() == {"syncs": 0, "action_runs": 0}
        assert (sent, calls) == ([], [])

        # Due, and the gate still defers without a time: still no sends,
        # and the next hold is a backoff, not a minute.
        await db.execute(
            update(SyncJob)
            .where(SyncJob.host_id.in_(host_ids))
            .values(
                gate_retry_at=datetime.now(UTC) - timedelta(seconds=1),
                created_at=datetime.now(UTC) - timedelta(hours=1),
            )
        )
        await db.commit()
        assert await _retry_held_async() == {"syncs": 0, "action_runs": 0}
        assert sent == []
        assert len(calls) == 300
        soonest = await db.scalar(
            select(func.min(SyncJob.gate_retry_at)).where(SyncJob.host_id.in_(host_ids))
        )
        assert soonest > datetime.now(UTC) + timedelta(minutes=14)
        assert soonest <= datetime.now(UTC) + timedelta(minutes=15, seconds=5)

    def test_the_backoff(self):
        from app.tasks.run_gate_points import MAX_BACKOFF_SECONDS, backoff_hold

        now = datetime.now(UTC)
        named = defer("x", now + timedelta(hours=3))
        assert backoff_hold(named, now - timedelta(days=1)) is named

        fresh = backoff_hold(defer("x"), now - timedelta(seconds=5)).retry_at
        assert timedelta(seconds=55) < fresh - now <= timedelta(seconds=65)
        old = backoff_hold(defer("x"), now - timedelta(days=2)).retry_at
        assert old - now <= timedelta(seconds=MAX_BACKOFF_SECONDS + 5)

    async def test_a_due_held_sync_refused_ends_without_a_send(self, db, sent):
        from app.tasks.run_gate_retry import _retry_held_async

        register_run_gate(LockWatchingGate(refuse("closed for good")))
        host_id = (await create_host(db)).id
        job_id = await _job(db, host_id, gate_retry_at=datetime.now(UTC) - timedelta(seconds=1))

        assert await _retry_held_async() == {"syncs": 0, "action_runs": 0}
        assert sent == []
        job = await _fresh(db, SyncJob, job_id)
        assert (job.status, job.error_message) == (JobStatus.failed, "Refused: closed for good")


async def test_a_held_ca_deploy_is_asked_about_again_as_a_ca_deploy(db, sent):
    """Stage 4 review: the retry passes no modules; a CA deploy has no
    module filter, so it used to come back to the gate as every module."""
    from app.ca_certs.actions import CA_CERT_MODULE_TYPE
    from app.tasks.run_gate_retry import _retry_held_async

    asked: list[tuple[str, ...]] = []

    async def gate(db, request: RunRequest) -> Verdict:
        asked.append(request.modules)
        return ALLOW

    register_run_gate(gate)
    host_id = (await create_host(db)).id
    await _job(
        db,
        host_id,
        module_type=CA_CERT_MODULE_TYPE,
        gate_retry_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    await _retry_held_async()
    assert asked[0] == ("ca_certs",)


# ---------------------------------------------------------------------------
# PR-25
# ---------------------------------------------------------------------------


async def _waited_host_run(db, *, host_target=True):
    """A run allowed at pick-up whose host run waited for a busy host and
    is now being sent again (``queued`` with the wait's reason)."""
    key = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=key.id)
    run = ActionRun(
        action_key="linux-upgrade",
        action_version="1.0",
        host_id=host.id if host_target else None,
        parameters={},
        parallelism=1,
        status="running",
        snapshot_enabled=False,
        verify_enabled=False,
        auto_rollback=False,
    )
    db.add(run)
    await db.flush()
    hr = ActionHostRun(
        action_run_id=run.id,
        host_id=host.id,
        status="queued",
        pending_reason="Host busy: sync #1",
    )
    db.add(hr)
    await db.commit()
    return run.id, hr.id, host.id


@pytest.mark.usefixtures("sample_pack")
class TestAskedAgainAfterAWait:
    async def test_a_refusal_after_the_wait_stops_it_before_the_playbook(
        self, db, fake_redis, bypass_preflight
    ):
        from app.tasks.action_host import _run_action_host_async

        gate = LockWatchingGate(refuse("the window closed"))
        register_run_gate(gate)
        run_id, hr_id, host_id = await _waited_host_run(db)

        run_ansible = MagicMock()
        with patch("app.ansible_runtime.runner.run_ansible", run_ansible):
            await _run_action_host_async(run_id, hr_id)

        run_ansible.assert_not_called()
        assert gate.locks_held == [0]
        hr = await _fresh(db, ActionHostRun, hr_id)
        assert (hr.status, hr.error_message) == ("failed", "Refused: the window closed")
        assert (await _fresh(db, ActionRun, run_id)).status == "failed"

    async def test_a_deferral_after_the_wait_holds_the_run(self, db, fake_redis, bypass_preflight):
        from app.tasks.action_host import _run_action_host_async
        from app.tasks.host_lock import dispatch_next_pending_for_host

        register_run_gate(
            LockWatchingGate(defer("not yet", datetime.now(UTC) + timedelta(hours=1)))
        )
        run_id, hr_id, host_id = await _waited_host_run(db)

        run_ansible = MagicMock()
        with patch("app.ansible_runtime.runner.run_ansible", run_ansible):
            await _run_action_host_async(run_id, hr_id)

        run_ansible.assert_not_called()
        hr = await _fresh(db, ActionHostRun, hr_id)
        assert (hr.status, hr.pending_reason) == ("pending", "not yet")
        run = await _fresh(db, ActionRun, run_id)
        assert (run.status, run.gate_retry_at is not None) == ("pending", True)
        # Held: not the host's next op until it is due.
        assert await dispatch_next_pending_for_host(db, host_id) is None

    async def test_a_run_that_never_waited_is_not_asked_again(
        self, db, fake_redis, bypass_preflight
    ):
        from app.tasks.run_gate_points import gate_waited_host_run

        gate = LockWatchingGate(refuse("no"))
        register_run_gate(gate)
        run_id, hr_id, _ = await _waited_host_run(db)
        await db.execute(
            update(ActionHostRun).where(ActionHostRun.id == hr_id).values(pending_reason=None)
        )
        await db.commit()

        assert await gate_waited_host_run(run_id, hr_id) is True
        assert gate.locks_held == []

    async def test_the_retry_task_sends_a_held_member_back_through_its_host(self, db, fake_redis):
        from app.tasks.run_gate_points import gate_waited_host_run
        from app.tasks.run_gate_retry import _retry_held_async

        gate = LockWatchingGate(defer("not yet", datetime.now(UTC) + timedelta(hours=1)))
        register_run_gate(gate)
        run_id, hr_id, _ = await _waited_host_run(db)
        assert await gate_waited_host_run(run_id, hr_id) is False
        # The test's transaction began before this; now() in it stays at
        # that moment. A hold that fell due since must still count as due
        # (CI ran slow enough for a one-second-old hold to look future).
        await asyncio.sleep(1.2)

        await db.execute(
            update(ActionRun)
            .where(ActionRun.id == run_id)
            .values(gate_retry_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
        gate.verdict = ALLOW
        with patch("app.tasks.action_orchestrator.send_host_task") as send:
            assert await _retry_held_async() == {"syncs": 0, "action_runs": 1}
        send.assert_called_once()
        assert send.call_args.args[1:] == (run_id, hr_id)


# ---------------------------------------------------------------------------
# C-068 (PR-36): the retry task under a slow gate
# ---------------------------------------------------------------------------


async def _held_syncs(db, n: int) -> list[int]:
    from app.models.host import Host

    hosts = [
        Host(hostname=f"slow-{i}.test", ip_address=f"10.8.{i // 250}.{i % 250 + 1}")
        for i in range(n)
    ]
    db.add_all(hosts)
    await db.flush()
    due = datetime.now(UTC) - timedelta(seconds=1)
    jobs = [
        SyncJob(host_id=h.id, status="pending", module_type="firewall", gate_retry_at=due)
        for h in hosts
    ]
    db.add_all(jobs)
    await db.commit()
    return [j.id for j in jobs]


async def _unheld_pending(db, job_ids) -> int:
    db.expire_all()
    return await db.scalar(
        select(func.count()).where(
            SyncJob.id.in_(job_ids),
            SyncJob.status == JobStatus.pending,
            SyncJob.gate_retry_at.is_(None),
        )
    )


class TestSlowGate:
    async def test_a_task_cut_short_leaves_every_row_held(self, db, sent):
        """300 held rows and a gate that stops answering after ten: when the
        task is stopped partway, each row was either asked or is still
        held. None is left pending without a hold."""
        from app.tasks import run_gate_retry

        asked: list[int] = []
        ten_answered = asyncio.Event()
        never = asyncio.Event()

        async def slow(_db, request):
            if len(asked) == 10:
                ten_answered.set()
                await never.wait()
            asked.append(request.sync_job_id)
            return defer("freeze")

        register_run_gate(slow)
        job_ids = await _held_syncs(db, 300)

        task = asyncio.ensure_future(run_gate_retry._retry_held_async())
        await asyncio.wait_for(ten_answered.wait(), timeout=30)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await db.rollback()

        assert len(asked) == 10
        assert await _unheld_pending(db, job_ids) == 0
        assert sent == []
        # The claimed batch the task did not finish is held by its lease,
        # not due again at once; the rest were never claimed.
        answered = await db.scalar(
            select(func.count()).where(SyncJob.id.in_(job_ids), SyncJob.pending_reason == "freeze")
        )
        leased = await db.scalar(
            select(func.count()).where(
                SyncJob.id.in_(job_ids),
                SyncJob.gate_retry_at > datetime.now(UTC) + timedelta(minutes=4),
                SyncJob.pending_reason.is_(None),
            )
        )
        assert answered == 10
        assert answered + leased == run_gate_retry.BATCH

    async def test_held_syncs_do_not_starve_held_action_runs(self, db, sent):
        """A backlog of held syncs that spends the budget still leaves a
        batch for the held action runs in the same tick."""
        from app.tasks import run_gate_retry

        register_run_gate(LockWatchingGate(defer("freeze")))
        await _held_syncs(db, 120)
        run_id, _hr, _host = await _waited_host_run(db)
        await db.execute(
            update(ActionRun)
            .where(ActionRun.id == run_id)
            .values(gate_retry_at=datetime.now(UTC) - timedelta(seconds=1))
        )
        await db.commit()
        asked_runs: list[int] = []

        async def record(row_id: int) -> bool:
            asked_runs.append(row_id)
            return False

        with (
            patch.object(run_gate_retry, "BATCH", 40),
            patch.object(run_gate_retry, "BUDGET_SECONDS", 0.0001),
            patch.object(run_gate_retry, "_retry_action_run", record),
        ):
            await run_gate_retry._retry_held_async()
        assert asked_runs == [run_id]

    async def test_the_budget_stops_claiming_new_batches(self, db, sent):
        from app.tasks import run_gate_retry

        register_run_gate(LockWatchingGate(defer("freeze")))
        job_ids = await _held_syncs(db, 120)
        with (
            patch.object(run_gate_retry, "BATCH", 40),
            patch.object(run_gate_retry, "BUDGET_SECONDS", 0.0001),
        ):
            await run_gate_retry._retry_held_async()

        asked = await db.scalar(
            select(func.count()).where(SyncJob.id.in_(job_ids), SyncJob.pending_reason == "freeze")
        )
        assert asked == 40, "one batch, then the budget was spent"
        assert await _unheld_pending(db, job_ids) == 0

    async def test_a_timed_out_gate_refuses_each_row_it_was_asked_about(self, db, sent):
        from app.tasks import run_gate_retry

        async def stuck(_db, _request):
            await asyncio.sleep(5)
            return ALLOW

        register_run_gate(stuck)
        job_ids = await _held_syncs(db, 3)
        with patch("app.run_gate.gate_timeout_seconds", return_value=0.01):
            await run_gate_retry._retry_held_async()
        db.expire_all()
        rows = (await db.execute(select(SyncJob).where(SyncJob.id.in_(job_ids)))).scalars().all()
        assert {(r.status, r.error_message) for r in rows} == {
            (JobStatus.failed, "Refused: run gate timed out")
        }
        assert sent == []

    async def test_the_claim_has_a_partial_index_on_both_tables(self, db, sent):
        """PR-42: the claim walks held rows by (gate_retry_at, id); both
        tables carry a partial index for it (migration 0068)."""
        rows = (
            await db.execute(
                text(
                    "SELECT indexname, indexdef FROM pg_indexes "
                    "WHERE indexname IN ('ix_sync_jobs_gate_held', 'ix_action_runs_gate_held')"
                )
            )
        ).all()
        assert {name for name, _ in rows} == {"ix_sync_jobs_gate_held", "ix_action_runs_gate_held"}
        for _name, definition in rows:
            assert "(gate_retry_at, id)" in definition
            assert "WHERE (gate_retry_at IS NOT NULL)" in definition

    async def test_a_claim_never_takes_more_than_a_batch(self, db, sent):
        from app.tasks import run_gate_retry

        job_ids = await _held_syncs(db, 300)
        taken: list[int] = []
        for _ in range(6):
            ids = await run_gate_retry._claim(SyncJob, ("pending",))
            assert len(ids) == run_gate_retry.BATCH
            taken += ids
        assert sorted(taken) == sorted(job_ids)
        assert await run_gate_retry._claim(SyncJob, ("pending",)) == []

    async def test_a_claimed_row_is_leased_and_not_claimed_again(self, db, sent):
        from app.tasks import run_gate_retry

        job_ids = await _held_syncs(db, 5)
        first = await run_gate_retry._claim(SyncJob, ("pending",))
        second = await run_gate_retry._claim(SyncJob, ("pending",))
        assert sorted(first) == sorted(job_ids)
        assert second == []
