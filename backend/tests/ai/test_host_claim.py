"""AI commands take part in the per-host queue (C-021).

A mutating AI command claims its host (``AIHostClaim``) for as long as it
runs, against the real ``check_host_busy``: syncs and action runs wait for
it, it waits for them, and nothing leaves a ``running`` claim behind.
"""

from __future__ import annotations

import dataclasses
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.ai import approvals, host_claim
from app.ai.host_claim import _release_queue as real_release_queue
from app.ai.loop import AgentLoop, LoopCaps
from app.ai.models import AIHostClaim, AISession, AIToolCall
from app.ai.safety import classify_command
from app.ai.tools import TOOL_REGISTRY, ToolResult
from app.models.action_run import ActionHostRun, ActionRun
from app.models.sync_job import SyncJob
from app.tasks.host_lock import check_host_busy, format_pending_reason
from tests.ai.fake_provider import FakeProvider, ScriptedTurn, call
from tests.conftest import create_host, create_ssh_key

RESTART = "systemctl restart nginx"


async def _host(db):
    key = await create_ssh_key(db)
    return await create_host(db, ssh_key_id=key.id)


async def _session(db, ai_provider, host, **kw) -> AISession:
    session = AISession(
        provider_id=ai_provider.id,
        mode=kw.pop("mode", "chat"),
        mission="fix nginx",
        autonomy_level=kw.pop("autonomy_level", "full_auto"),
        status=kw.pop("status", "running"),
        target_host_ids=[host.id],
        **kw,
    )
    db.add(session)
    await db.flush()
    return session


async def _sync(db, host_id: int, status: str = "running") -> SyncJob:
    job = SyncJob(
        host_id=host_id, status=status, module_type="firewall", started_at=datetime.now(UTC)
    )
    db.add(job)
    await db.flush()
    return job


async def _claims(db, host_id: int) -> list[AIHostClaim]:
    return list(
        (await db.execute(select(AIHostClaim).where(AIHostClaim.host_id == host_id)))
        .scalars()
        .all()
    )


def _session_cm(db):
    @asynccontextmanager
    async def _cm():
        yield db

    return _cm


class TestClaim:
    async def test_a_free_host_is_claimed_and_busy_for_everyone_else(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)

        held = await host_claim.claim(db, session, host.id)

        assert held.busy is None and held.row is not None
        assert held.row.status == "running"
        blocker = await check_host_busy(db, host.id)
        assert blocker is not None
        assert (blocker.kind, blocker.id) == ("ai_command", session.id)
        reason = await format_pending_reason(db, blocker)
        assert reason == f"Waiting for AI session {session.id}'s command on host {host.hostname}"

    async def test_a_busy_host_says_what_holds_it_and_claims_nothing(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        job = await _sync(db, host.id)

        held = await host_claim.claim(db, session, host.id)

        assert held.row is None
        assert held.busy is not None and (held.busy.kind, held.busy.id) == ("sync", job.id)
        assert await _claims(db, host.id) == []

    async def test_a_running_action_run_holds_the_host_too(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        run = ActionRun(
            action_key="k",
            action_version="1",
            host_id=host.id,
            parameters={},
            parallelism=1,
            status="running",
        )
        db.add(run)
        await db.flush()
        db.add(ActionHostRun(action_run_id=run.id, host_id=host.id, status="running"))
        await db.flush()

        held = await host_claim.claim(db, session, host.id)

        assert held.row is None and held.busy is not None

    async def test_two_running_claims_on_one_host_are_refused_by_the_index(
        self, db, ai_provider
    ) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        db.add(AIHostClaim(session_id=session.id, host_id=host.id))
        await db.flush()
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(AIHostClaim(session_id=session.id, host_id=host.id))
                await db.flush()

    async def test_the_sessions_own_action_run_does_not_hold_it_back(self, db, ai_provider) -> None:
        """``_builtin.ai_task``: the run holds the host already, so the
        command neither waits behind it nor claims."""
        host = await _host(db)
        other = await _host(db)
        run = ActionRun(
            action_key="_builtin.ai_task",
            action_version="1",
            host_id=host.id,
            parameters={},
            parallelism=1,
            status="running",
        )
        db.add(run)
        await db.flush()
        db.add(ActionHostRun(action_run_id=run.id, host_id=host.id, status="running"))
        await db.flush()
        session = await _session(db, ai_provider, host, action_run_id=run.id)

        held = await host_claim.claim(db, session, host.id)
        assert held.row is None and held.busy is None
        assert await _claims(db, host.id) == []

        # Another host is not the run's: the command claims it as usual.
        elsewhere = await host_claim.claim(db, session, other.id)
        assert elsewhere.row is not None

    @pytest.mark.parametrize(
        "classification,arguments",
        [
            ("read_only", {"host_id": "HOST"}),
            ("denied", {"host_id": "HOST"}),
            ("mutating", {}),
            ("mutating", {"host_id": "1"}),
            ("mutating", {"host_id": True}),
            ("mutating", {"host_id": 99999999}),  # made up: no such host
            ("mutating", {"host_id": "OTHER"}),  # a real host outside the session
        ],
    )
    async def test_reads_and_hosts_outside_the_session_claim_nothing(
        self, db, ai_provider, classification, arguments
    ) -> None:
        """The tool refuses those itself, as it did before the claim; a made-up
        id must not reach the claim's foreign key."""
        host = await _host(db)
        other = await _host(db)
        session = await _session(db, ai_provider, host)
        swap = {"HOST": host.id, "OTHER": other.id}
        arguments = {k: swap.get(v, v) if isinstance(v, str) else v for k, v in arguments.items()}
        held, refusal = await host_claim.claim_for_call(
            db, session, classification=classification, arguments=arguments
        )
        assert held is None and refusal is None
        assert await _claims(db, host.id) == []
        assert await _claims(db, other.id) == []


class TestWait:
    async def test_a_sync_that_ends_inside_the_wait_lets_the_command_run(
        self, db, ai_provider
    ) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        job = await _sync(db, host.id)

        async def sync_finishes(_seconds):  # noqa: ANN001
            job.status = "success"
            await db.flush()

        with patch("app.ai.host_claim.asyncio.sleep", side_effect=sync_finishes) as sleep:
            held, refusal = await host_claim.claim_for_call(
                db,
                session,
                classification="mutating",
                arguments={"host_id": host.id},
                wait_seconds=60,
            )

        sleep.assert_awaited_once()
        assert refusal is None
        assert held is not None and held.row is not None

    async def test_a_sync_that_outlasts_the_wait_refuses_the_command(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        job = await _sync(db, host.id)

        with patch("app.ai.host_claim.COMMAND_WAIT_SECONDS", 0):
            held, refusal = await host_claim.claim_for_call(
                db, session, classification="mutating", arguments={"host_id": host.id}
            )

        assert held is None
        assert refusal is not None and f"sync {job.id}" in refusal
        assert await _claims(db, host.id) == []


class TestRelease:
    async def test_release_closes_the_claim_and_hands_the_host_on(
        self, db, ai_provider, host_queue_release
    ) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        held = await host_claim.claim(db, session, host.id)

        await host_claim.release(db, held)

        [row] = await _claims(db, host.id)
        await db.refresh(row)
        assert row.status == "released" and row.released_at is not None
        assert await check_host_busy(db, host.id) is None
        host_queue_release.assert_awaited_once_with(host.id, after=f"ai_session_id={session.id}")
        # Twice is harmless: the finally blocks may meet an already-released one.
        await host_claim.release(db, held)
        host_queue_release.assert_awaited_once()

    async def test_a_sync_queued_behind_the_command_starts_when_it_ends(
        self, db, ai_provider, host_queue_release
    ) -> None:
        """The real ``release_host_queue``: the pending sync is sent on."""
        host_queue_release.side_effect = real_release_queue
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        held = await host_claim.claim(db, session, host.id)
        job = await _sync(db, host.id, status="pending")

        with (
            patch("app.db.task_session", new=_session_cm(db)),
            patch("app.tasks.host_sync_orchestrator.run_host_sync.delay") as delay,
        ):
            await host_claim.release(db, held)

        delay.assert_called_once()
        assert delay.call_args.kwargs["job_id"] == job.id


async def _old_claim(db, session, host, *, age: timedelta, tool_call=None) -> AIHostClaim:
    row = AIHostClaim(
        session_id=session.id,
        host_id=host.id,
        tool_call_id=tool_call.id if tool_call is not None else None,
        claimed_at=datetime.now(UTC) - age,
    )
    db.add(row)
    await db.flush()
    return row


async def _tool_call(db, session, *, finished: bool) -> AIToolCall:
    record = AIToolCall(
        session_id=session.id,
        tool_name="run_ssh_command",
        arguments={},
        classification="mutating",
        status="executed" if finished else "proposed",
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC) if finished else None,
    )
    db.add(record)
    await db.flush()
    return record


class TestReaper:
    async def test_a_claim_whose_session_ended_is_released(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host, status="failed")
        row = await _old_claim(db, session, host, age=timedelta(minutes=20))

        assert await host_claim.release_abandoned(db) == [host.id]
        await db.refresh(row)
        assert row.status == "released"

    async def test_a_claim_whose_call_finished_is_released(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        record = await _tool_call(db, session, finished=True)
        await _old_claim(db, session, host, age=timedelta(minutes=20), tool_call=record)

        assert await host_claim.release_abandoned(db) == [host.id]

    async def test_a_running_command_keeps_its_claim(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        record = await _tool_call(db, session, finished=False)
        await _old_claim(db, session, host, age=timedelta(minutes=20), tool_call=record)

        assert await host_claim.release_abandoned(db) == []

    async def test_a_recent_claim_is_kept_even_for_an_ended_session(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host, status="failed")
        await _old_claim(db, session, host, age=timedelta(minutes=2))

        assert await host_claim.release_abandoned(db) == []

    async def test_an_hour_old_claim_is_released_whatever_its_session_says(
        self, db, ai_provider
    ) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host)
        await _old_claim(db, session, host, age=timedelta(hours=2))

        assert await host_claim.release_abandoned(db) == [host.id]

    async def test_the_sweep_releases_it_and_moves_the_queue_on(self, db, ai_provider) -> None:
        from app.tasks.ai_remediation import _sweep

        host = await _host(db)
        session = await _session(db, ai_provider, host, status="cancelled")
        row = await _old_claim(db, session, host, age=timedelta(minutes=30))

        with (
            patch("app.db.task_session", new=_session_cm(db)),
            patch("app.tasks.host_lock.release_host_queue", new_callable=AsyncMock) as release,
        ):
            result = await _sweep()

        assert result["claims_abandoned"] == 1
        release.assert_any_await(host.id, after="an abandoned AI command")
        await db.refresh(row)
        assert row.status == "released"


def _ssh_runs(fake_run):
    handler = TOOL_REGISTRY["run_ssh_command"]
    return patch.dict(
        TOOL_REGISTRY, {"run_ssh_command": dataclasses.replace(handler, run=fake_run)}
    )


async def _running_claims(db, host_id: int) -> list[AIHostClaim]:
    return [c for c in await _claims(db, host_id) if (await db.refresh(c)) or c.status == "running"]


class TestAgentLoop:
    async def _run(self, db, ai_provider, host, fake_run, *, snapshot=(None, None)):
        session = await _session(db, ai_provider, host, status="queued")
        fake = FakeProvider(
            [
                ScriptedTurn(
                    tool_calls=[
                        call("run_ssh_command", host_id=host.id, command=RESTART, purpose="x")
                    ]
                ),
                ScriptedTurn(text="done"),
            ]
        )
        with (
            _ssh_runs(fake_run),
            patch("app.ai.loop.snapshot_if_mutating", new=AsyncMock(return_value=snapshot)),
        ):
            await AgentLoop(db, session, ai_provider, LoopCaps(), provider=fake).run()
        return session

    async def test_the_command_runs_holding_the_host_and_lets_go_after(
        self, db, ai_provider, host_queue_release
    ) -> None:
        host = await _host(db)
        seen = []

        async def fake_run(ctx, args):  # noqa: ANN001
            blocker = await check_host_busy(db, host.id)
            seen.append(blocker.kind if blocker else None)
            return ToolResult("exit status: 0", ok=True, target_host_id=host.id)

        session = await self._run(db, ai_provider, host, fake_run)

        assert seen == ["ai_command"]
        assert await _running_claims(db, host.id) == []
        [row] = await _claims(db, host.id)
        record = (
            await db.execute(select(AIToolCall).where(AIToolCall.session_id == session.id))
        ).scalar_one()
        assert row.tool_call_id == record.id
        host_queue_release.assert_awaited_once()

    async def test_a_raising_tool_still_lets_go(self, db, ai_provider) -> None:
        host = await _host(db)

        async def fake_run(ctx, args):  # noqa: ANN001
            raise RuntimeError("ssh blew up")

        await self._run(db, ai_provider, host, fake_run)
        assert len(await _claims(db, host.id)) == 1
        assert await _running_claims(db, host.id) == []

    async def test_a_failed_snapshot_still_lets_go(self, db, ai_provider) -> None:
        host = await _host(db)

        async def fake_run(ctx, args):  # noqa: ANN001
            raise AssertionError("a refused snapshot must stop the command")

        await self._run(db, ai_provider, host, fake_run, snapshot=(None, "snapshot failed"))
        assert len(await _claims(db, host.id)) == 1
        assert await _running_claims(db, host.id) == []

    async def test_a_made_up_host_is_refused_by_the_tool_not_the_claim(
        self, db, ai_provider
    ) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host, status="queued")
        fake = FakeProvider(
            [
                ScriptedTurn(
                    tool_calls=[
                        call("run_ssh_command", host_id=99999999, command=RESTART, purpose="x")
                    ]
                ),
                ScriptedTurn(text="done"),
            ]
        )
        outcome = await AgentLoop(db, session, ai_provider, LoopCaps(), provider=fake).run()

        assert outcome.status == "succeeded"
        tool_turn = fake.calls[1][0][-1]
        assert "not in scope" in tool_turn.content.lower()
        assert (await db.execute(select(AIHostClaim))).scalars().all() == [] or all(
            c.session_id != session.id
            for c in (await db.execute(select(AIHostClaim))).scalars().all()
        )

    async def test_a_read_claims_nothing(self, db, ai_provider) -> None:
        host = await _host(db)
        session = await _session(db, ai_provider, host, status="queued")
        fake = FakeProvider(
            [
                ScriptedTurn(
                    tool_calls=[
                        call(
                            "run_ssh_command",
                            host_id=host.id,
                            command="journalctl -u nginx -n 20",
                            purpose="x",
                        )
                    ]
                ),
                ScriptedTurn(text="done"),
            ]
        )

        async def fake_run(ctx, args):  # noqa: ANN001
            return ToolResult("ok", ok=True, target_host_id=host.id)

        with _ssh_runs(fake_run):
            await AgentLoop(db, session, ai_provider, LoopCaps(), provider=fake).run()
        assert await _claims(db, host.id) == []


class TestAgentSDKRunner:
    async def test_the_command_runs_holding_the_host_and_lets_go_after(
        self, db, ai_provider, host_queue_release
    ) -> None:
        from app.ai.agent_sdk.runner import AgentSDKRunner

        host = await _host(db)
        session = await _session(db, ai_provider, host)
        runner = AgentSDKRunner(db, session, ai_provider, LoopCaps())
        runner._ctx = None  # set by run(); the fake tool ignores it
        seen = []

        async def fake_run(ctx, args):  # noqa: ANN001
            blocker = await check_host_busy(db, host.id)
            seen.append(blocker.kind if blocker else None)
            return ToolResult("exit status: 0", ok=True, target_host_id=host.id)

        handler = dataclasses.replace(runner._permitted["run_ssh_command"], run=fake_run)
        with patch(
            "app.ai.agent_sdk.runner.snapshot_if_mutating",
            new=AsyncMock(return_value=(None, None)),
        ):
            result = await runner._execute_tool(
                handler, {"host_id": host.id, "command": RESTART, "purpose": "x"}
            )

        assert result.ok
        assert seen == ["ai_command"]
        assert await _running_claims(db, host.id) == []
        host_queue_release.assert_awaited_once()

    async def test_a_busy_host_refuses_without_a_snapshot(self, db, ai_provider) -> None:
        from app.ai.agent_sdk.runner import AgentSDKRunner

        host = await _host(db)
        session = await _session(db, ai_provider, host)
        job = await _sync(db, host.id)
        runner = AgentSDKRunner(db, session, ai_provider, LoopCaps())

        async def fake_run(ctx, args):  # noqa: ANN001
            raise AssertionError("must not run while the host is busy")

        handler = dataclasses.replace(runner._permitted["run_ssh_command"], run=fake_run)
        snapshot = AsyncMock(return_value=(None, None))
        with (
            patch("app.ai.host_claim.COMMAND_WAIT_SECONDS", 0),
            patch("app.ai.agent_sdk.runner.snapshot_if_mutating", new=snapshot),
        ):
            result = await runner._execute_tool(
                handler, {"host_id": host.id, "command": RESTART, "purpose": "x"}
            )

        assert not result.ok and f"sync {job.id}" in result.content
        snapshot.assert_not_awaited()
        assert await _claims(db, host.id) == []


class TestApprovedCommand:
    async def _approved(self, db, make_session, host):
        session = await make_session(
            "Fix nginx.", autonomy_level="approval", target_host_ids=[host.id]
        )
        approval = await approvals.park(
            db,
            session,
            tool_name="run_ssh_command",
            arguments={"host_id": host.id, "command": RESTART, "purpose": "nginx is down"},
            verdict=classify_command(RESTART),
        )
        approval.status = "approved"
        await db.commit()
        return session, approval

    async def test_it_goes_through_the_same_claim(
        self, db, make_session, host_queue_release
    ) -> None:
        host = await _host(db)
        session, approval = await self._approved(db, make_session, host)
        seen = []

        async def fake_run(ctx, args):  # noqa: ANN001
            blocker = await check_host_busy(db, host.id)
            seen.append(blocker.kind if blocker else None)
            return ToolResult("exit status: 0", ok=True, target_host_id=host.id)

        with (
            _ssh_runs(fake_run),
            patch("app.ai.approvals.snapshot_before_change", new=AsyncMock(return_value=None)),
        ):
            result = await approvals.execute_approved(db, session, approval)

        assert result.ok
        assert seen == ["ai_command"]
        assert await _running_claims(db, host.id) == []
        host_queue_release.assert_awaited_once()

    async def test_a_busy_host_is_reported_and_nothing_runs(self, db, make_session) -> None:
        host = await _host(db)
        session, approval = await self._approved(db, make_session, host)
        await _sync(db, host.id)

        async def fake_run(ctx, args):  # noqa: ANN001
            raise AssertionError("must not run while the host is busy")

        snapshot = AsyncMock()
        with (
            _ssh_runs(fake_run),
            patch("app.ai.host_claim.COMMAND_WAIT_SECONDS", 0),
            patch("app.ai.approvals.snapshot_before_change", new=snapshot),
        ):
            result = await approvals.execute_approved(db, session, approval)

        assert not result.ok
        assert result.content.startswith("The approved command was not run.")
        assert "approval again" in result.content
        snapshot.assert_not_awaited()
        record = (
            await db.execute(select(AIToolCall).where(AIToolCall.approval_id == approval.id))
        ).scalar_one()
        assert record.status == "blocked"
