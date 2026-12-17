"""The alert source seam (S-005): a registry of sources, one intake."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select

from app.ai.models import AlertEvent
from app.alerts.normalize import normalize
from app.alerts.sources import (
    AlertSource,
    alert_source_by_slug,
    get_alert_source,
    register_alert_source,
    reset_alert_sources,
    token_guarded,
)
from app.config import settings
from tests.conftest import create_host

pytestmark = pytest.mark.integration

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"}


def _fake_parse(payload):
    """A sender with its own shape: {"events": [{"name", "host", "since", "id"}]}."""
    out = []
    for e in payload.get("events", []):
        alert = normalize(
            {"alertname": e["name"], "host": e["host"], "severity": e.get("sev", "critical")},
            {},
            status=e.get("state", "firing"),
            starts_at=e["since"],
            ends_at=None,
            fingerprint=e["id"],
        )
        if alert:
            out.append(alert)
    return out


@pytest.fixture(autouse=True)
def sources(monkeypatch):
    monkeypatch.setattr(settings.alerts, "webhook_token", TOKEN)
    monkeypatch.setattr(settings.alerts, "allowed_sources", [])
    monkeypatch.setattr(settings.alerts, "webhook_hmac_secret", "")
    monkeypatch.setattr(settings.server, "trusted_proxies", [])
    reset_alert_sources()
    register_alert_source(
        AlertSource(key="fake", label="Fake", webhook_slug="fake", parse=_fake_parse)
    )
    register_alert_source(
        AlertSource(
            key="fake_signed",
            label="Signed",
            webhook_slug="signed",
            parse=_fake_parse,
            authenticate=lambda request: request.headers.get("X-Fake") == "yes",
            token_guarded=False,
        )
    )
    yield
    reset_alert_sources()


@pytest.fixture
async def intake(db):
    from app.models.app_setting import AppSetting
    from app.settings_service import invalidate_cache

    async def _set(on: bool):
        row = (
            await db.execute(select(AppSetting).where(AppSetting.key == "alerts.intake_enabled"))
        ).scalar_one_or_none()
        if row:
            row.value = "1" if on else "0"
        else:
            db.add(AppSetting(key="alerts.intake_enabled", value="1" if on else "0"))
        await db.flush()
        invalidate_cache()

    await _set(True)
    with patch("app.tasks.celery_app.send_task") as send:
        yield SimpleNamespace(set=_set, send=send)
    invalidate_cache()


def _events(host="web-1", fp="z-1"):
    return {
        "events": [{"name": "CPUHigh", "host": host, "since": "2026-12-17T10:00:00Z", "id": fp}]
    }


async def _post(app, path, body, headers=AUTH):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        return await c.post(path, content=json.dumps(body).encode(), headers=headers)


class TestRegistry:
    def test_builtins(self):
        assert get_alert_source("grafana_webhook").webhook_path == "/api/webhooks/alerts/grafana"
        assert get_alert_source("alertmanager_poll").webhook_path is None
        assert alert_source_by_slug("fake").key == "fake"

    def test_duplicates_are_refused(self):
        with pytest.raises(ValueError, match="already registered"):
            register_alert_source(AlertSource(key="fake", label="x", parse=_fake_parse))
        with pytest.raises(ValueError, match="slug"):
            register_alert_source(
                AlertSource(key="other", label="x", webhook_slug="fake", parse=_fake_parse)
            )
        with pytest.raises(ValueError, match="characters"):
            register_alert_source(AlertSource(key="k" * 33, label="x", parse=_fake_parse))

    def test_token_guarded(self):
        assert token_guarded("grafana_webhook") is True
        assert token_guarded("alertmanager_poll") is False
        assert token_guarded("fake_signed") is False
        assert token_guarded("gone_extension") is True


class TestIntake:
    async def test_a_new_source_records_dedupes_matches_and_queues(self, app, db, intake):
        host = await create_host(db, hostname="web-1")
        resp = await _post(app, "/api/webhooks/alerts/fake", _events())
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"status": "accepted", "recorded": 1, "investigating": 1}
        resp = await _post(app, "/api/webhooks/alerts/fake", _events())
        assert resp.json()["investigating"] == 0
        rows = (
            (await db.execute(select(AlertEvent).where(AlertEvent.source == "fake")))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].host_id == host.id
        assert rows[0].dedup_count == 2
        assert intake.send.call_count == 1
        assert intake.send.call_args.args[0] == "app.tasks.alert_handling.handle_alert"

    async def test_refusals(self, app, db, intake):
        resp = await _post(app, "/api/webhooks/alerts/fake", _events(), headers={})
        assert resp.status_code == 401
        resp = await _post(app, "/api/webhooks/alerts/signed", _events())
        assert resp.status_code == 401
        resp = await _post(app, "/api/webhooks/alerts/nope", _events())
        assert resp.status_code == 404
        assert (await db.execute(select(AlertEvent))).first() is None
        resp = await _post(app, "/api/webhooks/alerts/signed", _events(), headers={"X-Fake": "yes"})
        assert resp.status_code == 200

    async def test_intake_off_is_ignored(self, app, intake):
        await intake.set(False)
        resp = await _post(app, "/api/webhooks/alerts/fake", _events())
        assert resp.json() == {"status": "ignored", "reason": "alert intake is disabled"}

    async def test_both_grafana_paths_land_on_one_row(self, app, db, intake):
        payload = {
            "status": "firing",
            "alerts": [
                {
                    "status": "firing",
                    "labels": {"alertname": "DiskFull", "instance": "nowhere"},
                    "annotations": {},
                    "startsAt": "2026-12-17T10:00:00Z",
                    "fingerprint": "fp-disk",
                }
            ],
        }
        assert (await _post(app, "/api/webhooks/grafana-alerts", payload)).status_code == 200
        assert (await _post(app, "/api/webhooks/alerts/grafana", payload)).status_code == 200
        rows = (await db.execute(select(AlertEvent))).scalars().all()
        assert [(r.source, r.dedup_count) for r in rows] == [("grafana_webhook", 2)]


class TestTokenGuardedDrivesTheChecks:
    async def test_alert_actions_and_full_auto(self, db, monkeypatch):
        from app.ai.alert_autonomy import _full_auto_refusal
        from app.alerts.labels import _guard

        monkeypatch.setattr(settings.alerts, "webhook_token", "short")
        entry = SimpleNamespace(
            action_key="noop", target_kind="host", target_id=1, id=1, cooldown_minutes=0
        )
        now = datetime.now(UTC)
        for source, guarded in (("fake", True), ("fake_signed", False)):
            event = SimpleNamespace(source=source, status="firing", host_id=1)
            status, _why = await _guard(db, entry, event, now)
            assert (status == "skipped_token") is guarded, source
            refusal = await _full_auto_refusal(db, event)
            assert ("token is shorter" in (refusal or "")) is guarded, source
