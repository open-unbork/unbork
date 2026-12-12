"""C-013: notifications for sync failures, drift and CA certificate expiry."""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.ca_certs.models import CACertRule, CertState
from app.models.app_setting import AppSetting
from app.models.host_module_status import HostModuleStatus
from app.models.sync_job import JobStatus, SyncJob
from app.models.user import User
from app.notifications.events import EVENT_KEYS
from app.notifications.models import Notification, NotificationSubscription, SMTPSettings
from app.notifications.service import scan_expiring_ca_certs
from app.settings_service import invalidate_cache
from app.tasks.host_sync_orchestrator import _finalise_run
from tests.conftest import create_group, create_host, create_ssh_key

pytestmark = pytest.mark.integration

NEW_EVENTS = ("sync_failed", "drift_detected", "ca_cert_expiring")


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


async def _subscriber(db, events=NEW_EVENTS) -> User:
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


async def _queued(db, event: str) -> list[Notification]:
    return list(
        (
            await db.execute(
                select(Notification)
                .where(Notification.event_type == event)
                .order_by(Notification.id)
            )
        )
        .scalars()
        .all()
    )


def test_the_three_events_are_offered():
    assert set(NEW_EVENTS) <= EVENT_KEYS


async def test_the_events_route_lists_them(superuser_client):
    resp = await superuser_client.get("/api/notifications/events")
    assert resp.status_code == 200, resp.text
    keys = {e["key"] for e in resp.json()}
    assert set(NEW_EVENTS) <= keys


# ---------------------------------------------------------------------------
# sync_failed
# ---------------------------------------------------------------------------


async def _job(db):
    host = await create_host(db, hostname=f"web-{uuid.uuid4().hex[:6]}")
    job = SyncJob(host_id=host.id, status=JobStatus.running, module_type="bulk")
    db.add(job)
    await db.flush()
    return host, job


async def _finalise(db, job, host, outcomes, *, error_message=None):
    with patch.object(db, "commit", side_effect=db.flush):
        return await _finalise_run(
            db,
            job_id=job.id,
            host_id=host.id,
            module_filter=None,
            seeded_modules=list(outcomes),
            module_outcomes=outcomes,
            triggered_by_user_id=None,
            firewall_pre_error=False,
            error_message=error_message,
        )


async def test_a_failed_sync_queues_one_message_even_when_finalised_twice(db, smtp_on):
    user = await _subscriber(db)
    host, job = await _job(db)

    assert await _finalise(db, job, host, {"cron": "error", "packages": "in_sync"}) == "failed"
    # A second failure path (the sweeper, the BUG-39 compensation) for the same job.
    await _finalise(db, job, host, {"cron": "error"}, error_message="swept")

    rows = await _queued(db, "sync_failed")
    assert len(rows) == 1
    assert rows[0].user_id == user.id
    assert host.hostname in rows[0].subject
    assert "cron: error" in rows[0].body
    assert "packages" not in rows[0].body
    assert rows[0].link_path == f"/hosts/{host.id}"


async def test_a_successful_sync_queues_nothing(db, smtp_on):
    await _subscriber(db)
    host, job = await _job(db)
    assert await _finalise(db, job, host, {"cron": "in_sync"}) == "success"
    assert await _queued(db, "sync_failed") == []


async def test_without_smtp_a_failed_sync_queues_nothing(db):
    await _subscriber(db)
    host, job = await _job(db)
    assert await _finalise(db, job, host, {"cron": "error"}) == "failed"
    assert await _queued(db, "sync_failed") == []


async def test_a_sync_still_finishes_when_queueing_fails(db, smtp_on):
    await _subscriber(db)
    host, job = await _job(db)
    with patch("app.notifications.service.pg_insert", side_effect=RuntimeError("boom")):
        assert await _finalise(db, job, host, {"cron": "error"}) == "failed"
    assert job.status == "failed"
    assert await _queued(db, "sync_failed") == []


# ---------------------------------------------------------------------------
# drift_detected
# ---------------------------------------------------------------------------


@pytest.fixture
def sweep_on(db, monkeypatch):
    """``task_session()`` is the test session; its commit flushes and its
    rollback is recorded (a real one would take the fixtures with it)."""
    outcomes: list[str] = []

    @contextlib.asynccontextmanager
    async def _fake_task_session():
        yield db

    async def _commit():
        outcomes.append("commit")
        await db.flush()

    async def _rollback():
        outcomes.append("rollback")

    monkeypatch.setattr("app.db.task_session", _fake_task_session)
    monkeypatch.setattr(db, "commit", _commit)
    monkeypatch.setattr(db, "rollback", _rollback)
    return outcomes


async def _drift_host(db, status="in_sync"):
    ssh = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=ssh.id, hostname=f"db-{uuid.uuid4().hex[:6]}")
    hms = HostModuleStatus(
        host_id=host.id, module_type="cron", sync_status=status, drift_check_enabled=True
    )
    db.add(hms)
    await db.flush()
    return host, hms


async def _drifts(host, hms, session):
    hms.sync_status = "out_of_sync"
    return True


async def test_drift_notifies_on_the_transition_only(db, smtp_on, sweep_on):
    from app.tasks.drift_sweep import check_host

    await _subscriber(db)
    host, hms = await _drift_host(db)

    assert await check_host(db, "cron", _drifts, host.id) == "checked"
    rows = await _queued(db, "drift_detected")
    assert len(rows) == 1
    assert rows[0].subject.endswith(f"Drift on {host.hostname}: cron")
    assert rows[0].dedupe_key.startswith(f"drift:{host.id}:cron:")

    # The next sweep, still drifted: nothing new.
    assert await check_host(db, "cron", _drifts, host.id) == "checked"
    assert len(await _queued(db, "drift_detected")) == 1


async def test_a_module_creating_its_row_out_of_sync_notifies(db, smtp_on, sweep_on):
    from app.tasks.drift_sweep import check_host

    await _subscriber(db)
    ssh = await create_ssh_key(db)
    host = await create_host(db, ssh_key_id=ssh.id)

    async def creates(h, m, session):
        session.add(HostModuleStatus(host_id=h.id, module_type="cron", sync_status="out_of_sync"))
        return True

    await check_host(db, "cron", creates, host.id)
    assert len(await _queued(db, "drift_detected")) == 1


async def test_a_discarded_verdict_notifies_nothing(db, smtp_on, sweep_on):
    from app.tasks.drift_sweep import check_host

    await _subscriber(db)
    host, hms = await _drift_host(db)

    async def claimed_mid_check(h, m, session):
        m.sync_status = "out_of_sync"
        session.add(SyncJob(host_id=h.id, status=JobStatus.running, module_type="bulk"))
        await session.flush()
        return True

    with patch("app.notifications.service.notify_drift_detected") as notify:
        assert await check_host(db, "cron", claimed_mid_check, host.id) == "deferred"
    notify.assert_not_called()


async def test_drift_without_smtp_queues_nothing(db, sweep_on):
    from app.tasks.drift_sweep import check_host

    await _subscriber(db)
    host, _ = await _drift_host(db)
    assert await check_host(db, "cron", _drifts, host.id) == "checked"
    assert await _queued(db, "drift_detected") == []


async def test_a_drift_check_finishes_when_queueing_fails(db, smtp_on, sweep_on):
    from app.tasks.drift_sweep import check_host

    await _subscriber(db)
    host, hms = await _drift_host(db)
    with patch("app.notifications.service.pg_insert", side_effect=RuntimeError("boom")):
        assert await check_host(db, "cron", _drifts, host.id) == "checked"
    assert hms.sync_status == "out_of_sync"
    assert sweep_on[-1] == "commit"


# ---------------------------------------------------------------------------
# ca_cert_expiring
# ---------------------------------------------------------------------------

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


async def _cert(db, not_after, *, state=CertState.present):
    group = await create_group(db, name=f"g-{uuid.uuid4().hex[:6]}")
    rule = CACertRule(
        group_id=group.id,
        name="Home CA",
        pem_content="-----BEGIN CERTIFICATE-----\nx\n-----END CERTIFICATE-----",
        fingerprint_sha256=uuid.uuid4().hex,
        subject="CN=Home CA",
        issuer="CN=Home CA",
        not_after=not_after,
        state=state,
    )
    db.add(rule)
    await db.flush()
    return rule, group


async def test_a_certificate_crossing_seven_days_notifies_once(db, smtp_on):
    await _subscriber(db)
    rule, group = await _cert(db, NOW + timedelta(days=6, hours=23))

    assert await scan_expiring_ca_certs(db, now=NOW) == 1
    rows = await _queued(db, "ca_cert_expiring")
    assert len(rows) == 1
    assert rows[0].subject.endswith("Home CA expires in 7 days")
    assert rows[0].dedupe_key == f"ca_cert:{rule.id}:{rule.not_after:%Y%m%d}:7"
    assert group.name in rows[0].body
    assert rows[0].link_path == f"/groups/{group.id}?tab=config&module=ca-certs"

    await scan_expiring_ca_certs(db, now=NOW)
    assert len(await _queued(db, "ca_cert_expiring")) == 1


async def test_an_expired_certificate_notifies_on_expiry(db, smtp_on):
    await _subscriber(db)
    await _cert(db, NOW - timedelta(hours=2))
    await scan_expiring_ca_certs(db, now=NOW)
    rows = await _queued(db, "ca_cert_expiring")
    assert len(rows) == 1
    assert rows[0].subject.endswith("Home CA has expired")


async def test_between_thresholds_nothing_is_sent(db, smtp_on):
    await _subscriber(db)
    await _cert(db, NOW + timedelta(days=10))
    await _cert(db, NOW - timedelta(days=3))
    assert await scan_expiring_ca_certs(db, now=NOW) == 0


async def test_an_absent_rule_notifies_nothing(db, smtp_on):
    await _subscriber(db)
    await _cert(db, NOW + timedelta(days=6, hours=23), state=CertState.absent)
    assert await scan_expiring_ca_certs(db, now=NOW) == 0


async def test_the_scan_without_smtp_queues_nothing(db):
    await _subscriber(db)
    await _cert(db, NOW + timedelta(days=6, hours=23))
    assert await scan_expiring_ca_certs(db, now=NOW) == 0
    assert await _queued(db, "ca_cert_expiring") == []


async def test_the_scan_finishes_when_queueing_fails(db, smtp_on):
    await _subscriber(db)
    await _cert(db, NOW + timedelta(days=6, hours=23))
    with patch("app.notifications.service.pg_insert", side_effect=RuntimeError("boom")):
        assert await scan_expiring_ca_certs(db, now=NOW) == 0


async def test_a_certificate_replaced_in_place_is_told_again(db, smtp_on):
    await _subscriber(db)
    rule, _group = await _cert(db, NOW + timedelta(days=6, hours=23))
    assert await scan_expiring_ca_certs(db, now=NOW) == 1

    later = NOW + timedelta(days=200)
    rule.not_after = later + timedelta(days=6, hours=23)  # the new certificate
    await db.flush()
    assert await scan_expiring_ca_certs(db, now=later) == 1
    assert len(await _queued(db, "ca_cert_expiring")) == 2
