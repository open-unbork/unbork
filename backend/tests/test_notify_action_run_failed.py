"""C-012: an email when an action run ends failed or partly failed."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.models.action_run import ActionHostRun, ActionRun
from app.models.app_setting import AppSetting
from app.models.scheduled_action import ScheduledAction
from app.models.user import User
from app.notifications.models import Notification, NotificationSubscription, SMTPSettings
from app.notifications.service import notify_action_run_failed, notify_if_run_failed
from app.settings_service import invalidate_cache
from tests.conftest import create_host, create_ssh_key

EVENT = "action_run_failed"


@pytest.fixture(autouse=True)
def _clear_settings_cache():
    invalidate_cache()
    yield
    invalidate_cache()


@pytest.fixture
async def smtp_on(db):
    db.add(
        SMTPSettings(
            id=1,
            enabled=True,
            host="mail.home.arpa",
            port=587,
            tls_mode="starttls",
            from_address="unbork@home.arpa",
        )
    )
    db.add(AppSetting(key="notifications.public_url", value="https://unbork.example.com"))
    await db.flush()
    invalidate_cache()


async def _subscriber(db, events=(EVENT,)) -> User:
    user = User(
        email=f"u{uuid.uuid4().hex[:8]}@home.arpa",
        hashed_password="x",
        is_active=True,
        is_superuser=False,
        role="operator",
        is_verified=True,
    )
    db.add(user)
    await db.flush()
    for event in events:
        db.add(NotificationSubscription(user_id=user.id, event_type=event, channel="email"))
    await db.flush()
    return user


async def _queued(db) -> list[Notification]:
    return list(
        (
            await db.execute(
                select(Notification)
                .where(Notification.event_type == EVENT)
                .order_by(Notification.id)
            )
        )
        .scalars()
        .all()
    )


async def _run(db, *, status="failed", hosts=(("web-1", "failed"),), **kw) -> ActionRun:
    start = datetime(2026, 12, 9, 3, 0, tzinfo=UTC)
    run = ActionRun(
        action_key=kw.pop("action_key", "linux-upgrade"),
        action_version="1.0",
        parameters={},
        parallelism=1,
        status=status,
        target_kind="group",
        target_label="web",
        started_at=start,
        finished_at=start + timedelta(minutes=5),
        **kw,
    )
    db.add(run)
    await db.flush()
    for name, host_status, *rest in hosts:
        extra = rest[0] if rest else {}
        db.add(
            ActionHostRun(
                action_run_id=run.id, hostname=name, status=host_status, host_id=None, **extra
            )
        )
    await db.flush()
    return run


class TestTheMessage:
    async def test_a_failed_run_queues_one_per_subscriber(self, db, smtp_on):
        await _subscriber(db)
        await _subscriber(db)
        await _subscriber(db, events=("alert_fired",))
        run = await _run(db, error_message="Refused: no snapshot is possible for web-1")

        assert await notify_action_run_failed(db, run) == 2
        rows = await _queued(db)
        assert len(rows) == 2
        row = rows[0]
        assert row.subject.endswith("failed on web")
        assert row.link_path == f"/actions/runs/{run.id}"
        assert row.dedupe_key == f"action_run_failed:{run.id}"
        assert "Action:    linux-upgrade" in row.body
        assert "Started:   by hand" in row.body
        assert "Refused: no snapshot is possible for web-1" in row.body
        assert "Failed hosts:" in row.body

    async def test_a_partial_run_names_the_count(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(
            db, status="partial", hosts=(("a", "failed"), ("b", "succeeded"), ("c", "succeeded"))
        )
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        assert row.subject.endswith("partly failed on web (1 of 3 hosts)")
        assert "Status:    partial, 1 of 3 hosts failed" in row.body

    @pytest.mark.parametrize("status", ["succeeded", "cancelled", "running"])
    async def test_other_statuses_queue_nothing(self, db, smtp_on, status):
        await _subscriber(db)
        run = await _run(db, status=status)
        assert await notify_action_run_failed(db, run) == 0
        assert await _queued(db) == []

    async def test_a_second_call_queues_nothing_more(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(db)
        await notify_if_run_failed(db, run.id, commit=False)
        await notify_if_run_failed(db, run.id, commit=False)
        assert len(await _queued(db)) == 1

    async def test_a_scheduled_run_says_so(self, db, smtp_on):
        await _subscriber(db)
        key = await create_ssh_key(db)
        host = await create_host(db, ssh_key_id=key.id, hostname="sched-host")
        schedule = ScheduledAction(
            target_kind="host",
            target_id=host.id,
            action_key="linux-upgrade",
            schedule_cron="0 3 * * *",
            enabled=True,
        )
        db.add(schedule)
        await db.flush()
        run = await _run(db, scheduled_action_id=schedule.id)
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        assert row.subject.endswith("failed on web (scheduled)")
        assert f"Started:   by schedule #{schedule.id} (0 3 * * *)" in row.body

    async def test_an_alert_run_says_so(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(db)
        # An alert-started run, without building the alert row it points at.
        fields = {c.key: getattr(run, c.key) for c in ActionRun.__table__.columns}
        await notify_action_run_failed(db, SimpleNamespace(**{**fields, "alert_event_id": 7}))
        (row,) = await _queued(db)
        assert "Started:   by an alert" in row.body

    async def test_smtp_off_queues_nothing(self, db):
        await _subscriber(db)
        run = await _run(db)
        assert await notify_action_run_failed(db, run) == 0
        assert await _queued(db) == []

    async def test_a_host_reason_is_one_line(self, db, smtp_on):
        await _subscriber(db)
        output = (
            "TASK [upgrade] ****\n"
            'fatal: [web-1]: FAILED! => {"changed": false, "msg": "dpkg was interrupted\\n'
            'run dpkg --configure -a"}\n'
        )
        run = await _run(db, hosts=(("web-1", "failed", {"output": output}),))
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        line = next(x for x in row.body.splitlines() if x.startswith("  web-1: "))
        assert "dpkg was interrupted" in line

    async def test_the_error_message_when_the_log_has_no_reason(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(
            db, hosts=(("web-1", "failed", {"error_message": "host unreachable (preflight)"}),)
        )
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        assert "  web-1: host unreachable (preflight)" in row.body

    async def test_ten_hosts_then_a_count(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(db, hosts=tuple((f"h{i:02d}", "failed") for i in range(13)))
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        assert "  h09: " in row.body
        assert "  h10: " not in row.body
        assert "  and 3 more" in row.body

    async def test_a_host_awaiting_confirmation_is_named(self, db, smtp_on):
        await _subscriber(db)
        run = await _run(
            db,
            hosts=(
                (
                    "db-1",
                    "failed",
                    {"rollback_state": "awaiting_confirmation", "unquiesce_owed": True},
                ),
                ("web-2", "failed", {"rollback_state": "rolled_back"}),
            ),
        )
        await notify_action_run_failed(db, run)
        (row,) = await _queued(db)
        assert (
            "  db-1: the rollback waits for a person to confirm or decline it on the run page; "
            "its snapshot is kept. It is closed to users until then."
        ) in row.body
        assert "  web-2: rolled back to its pre-run snapshot." in row.body

    async def test_the_event_is_offered(self, superuser_client):
        resp = await superuser_client.get("/api/notifications/events")
        assert resp.status_code == 200
        (event,) = [e for e in resp.json() if e["key"] == EVENT]
        assert event["label"] == "Action run failed"
        assert "scheduled run" in event["description"]


# ---------------------------------------------------------------------------
# The terminal sites
# ---------------------------------------------------------------------------


@pytest.fixture
def task_session_is_db(db):
    @asynccontextmanager
    async def _fake():
        yield db

    with (
        patch("app.db.task_session", new=_fake),
        patch("app.tasks.action_sweeper.task_session", new=_fake),
    ):
        yield


class TestTheTerminalSites:
    async def test_finalise_run_if_complete(self, db, smtp_on, task_session_is_db):
        from app.tasks.action_orchestrator import finalise_run_if_complete

        await _subscriber(db)
        run = await _run(db, status="running", hosts=(("a", "failed"), ("b", "succeeded")))
        await db.commit()

        assert await finalise_run_if_complete(run.id) == "partial"
        assert len(await _queued(db)) == 1

    async def test_a_notification_failure_leaves_the_run_closed(
        self, db, smtp_on, task_session_is_db
    ):
        from app.tasks.action_orchestrator import finalise_run_if_complete

        await _subscriber(db)
        run = await _run(db, status="running", hosts=(("a", "failed"),))
        await db.commit()

        with patch(
            "app.notifications.service.notify_action_run_failed", side_effect=RuntimeError("boom")
        ):
            assert await finalise_run_if_complete(run.id) == "failed"
        await db.refresh(run)
        assert run.status == "failed"

    async def test_the_group_aggregate(self, db, smtp_on, task_session_is_db):
        from app.tasks.action_group import _aggregate_and_finalise

        class _Redis:
            def publish(self, *_a):
                return 0

        await _subscriber(db)
        run = await _run(db, status="running", hosts=(("a", "failed"), ("b", "failed")))
        await db.commit()

        await _aggregate_and_finalise(run.id, f"actions.run.{run.id}", _Redis())
        (row,) = await _queued(db)
        assert row.subject.endswith("failed on web")

    async def test_the_sweeper(self, db, smtp_on, task_session_is_db):
        from app.tasks.action_sweeper import _sweep_stale_runs

        await _subscriber(db)
        run = await _run(db, status="running", hosts=(("a", "failed"),))
        await db.commit()

        finalised, failed, _resumed, _dispatched = await _sweep_stale_runs(datetime.now(UTC))
        assert run.id in finalised + failed
        (row,) = await _queued(db)
        assert row.dedupe_key == f"action_run_failed:{run.id}"


async def test_many_rollbacks_are_capped_like_the_failed_hosts(db, smtp_on):
    """Stage 4 review: one line per rolled-back host made a 500-host run's
    body 500 lines long, once per subscriber."""
    await _subscriber(db)
    run = await _run(
        db,
        status="partial",
        hosts=tuple(
            (f"r{i:02d}", "succeeded", {"rollback_state": "rolled_back"}) for i in range(13)
        )
        + (("bad", "failed", {"output": "TASK [x]\nfatal: boom"}),),
    )
    await notify_action_run_failed(db, run)
    (row,) = await _queued(db)
    assert "  r09: rolled back" in row.body
    assert "  r10: rolled back" not in row.body
    assert "  and 3 more on the run page" in row.body
