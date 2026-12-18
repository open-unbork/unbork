"""Zabbix alert intake (C-046), through the S-005 seam.

The payloads under tests/fixtures/zabbix/ are what the shipped media
type's script sends (docs/examples/zabbix/unbork-media-type.yaml).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import select

from app.ai.alerts import meets_severity
from app.ai.models import AlertEvent
from app.alerts.labels import requested_action
from app.alerts.zabbix import SEVERITIES, fingerprint, from_zabbix_webhook
from app.config import settings
from tests.conftest import create_host

pytestmark = pytest.mark.integration

FIXTURES = Path(__file__).parent / "fixtures" / "zabbix"
TOKEN = "z" * 40
PATH = "/api/webhooks/alerts/zabbix"


def _load(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture(autouse=True)
def config(monkeypatch):
    monkeypatch.setattr(settings.alerts, "webhook_token", TOKEN)
    monkeypatch.setattr(settings.alerts, "allowed_sources", [])
    monkeypatch.setattr(settings.alerts, "webhook_hmac_secret", "")
    monkeypatch.setattr(settings.server, "trusted_proxies", [])


@pytest.fixture
async def intake(db):
    from app.models.app_setting import AppSetting
    from app.settings_service import invalidate_cache

    db.add(AppSetting(key="alerts.intake_enabled", value="1"))
    await db.flush()
    invalidate_cache()
    with patch("app.tasks.celery_app.send_task") as send:
        yield send
    invalidate_cache()


async def _post(app, body: dict, token: str = TOKEN):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as c:
        return await c.post(
            PATH,
            content=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )


class TestParser:
    def test_problem(self):
        [a] = from_zabbix_webhook(_load("problem"))
        assert a.alertname == "High CPU utilization (over 90% for 5m)"
        assert a.is_firing and a.severity == "critical"
        assert a.labels["zabbix_severity"] == "High"
        assert a.labels["hostname"] == "zbx-web-1" and a.labels["instance"] == "10.20.0.11"
        assert a.labels["scope"] == "performance"
        assert a.fingerprint == fingerprint("https://zabbix.example", "4711")
        assert a.annotations["description"] == "Current utilization: 97 %"

    def test_recovery_and_update(self):
        [r] = from_zabbix_webhook(_load("recovery"))
        assert r.status == "resolved" and r.ends_at is not None
        assert r.fingerprint == from_zabbix_webhook(_load("problem"))[0].fingerprint
        assert from_zabbix_webhook(_load("update")) == []

    @pytest.mark.parametrize("missing", ["event_id", "event_name", "started"])
    def test_incomplete_payloads_record_nothing(self, missing):
        body = _load("problem")
        body[missing] = ""
        assert from_zabbix_webhook(body) == []

    def test_a_tag_cannot_override_the_core_labels(self):
        body = _load("problem")
        body["tags"] = [{"tag": "severity", "value": "info"}, {"tag": "hostname", "value": "x"}]
        [a] = from_zabbix_webhook(body)
        assert a.severity == "critical" and a.labels["hostname"] == "zbx-web-1"

    def test_a_tag_cannot_name_the_host(self):
        body = _load("problem")
        del body["host"], body["host_ip"]
        body["tags"] = [
            {"tag": "unbork_hostname", "value": "prod-db"},
            {"tag": "hostname", "value": "prod-db"},
            {"tag": "node", "value": "prod-db"},
            {"tag": "service", "value": "web"},
        ]
        [a] = from_zabbix_webhook(body)
        assert "prod-db" not in a.labels.values()
        assert a.labels["service"] == "web"

    @pytest.mark.parametrize(
        ("field", "value"), [("started", "99999999999999999"), ("tags", 5), ("tags", "x")]
    )
    def test_malformed_fields_do_not_raise(self, field, value):
        body = _load("problem")
        body[field] = value
        from_zabbix_webhook(body)  # no exception: a 500 would make Zabbix retry forever

    def test_epoch_timestamps_are_accepted(self):
        body = _load("problem")
        body["started"] = "1797501600"
        [a] = from_zabbix_webhook(body)
        assert a.starts_at.year == 2026

    def test_severity_mapping_under_the_unchanged_policy(self):
        assert [SEVERITIES[n][0] for n in range(6)] == [
            "info",
            "info",
            "warning",
            "warning",
            "critical",
            "critical",
        ]
        # A "critical" threshold: High and Disaster meet it, Average does not.
        assert meets_severity(SEVERITIES[4][0], "critical")
        assert meets_severity(SEVERITIES[5][0], "critical")
        assert not meets_severity(SEVERITIES[3][0], "critical")

    def test_a_tag_asks_for_an_action(self):
        [a] = from_zabbix_webhook(_load("problem"))
        assert requested_action(a.labels) == "restart-nginx"


class TestWebhook:
    async def test_problem_repeat_and_recovery(self, app, db, intake):
        host = await create_host(db, hostname="zbx-web-1")
        resp = await _post(app, _load("problem"))
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"status": "accepted", "recorded": 1, "investigating": 1}
        await _post(app, _load("problem"))
        rows = (
            (await db.execute(select(AlertEvent).where(AlertEvent.source == "zabbix_webhook")))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].host_id == host.id and rows[0].dedup_count == 2
        assert intake.call_count == 1  # queued for handle_alert once

        await _post(app, _load("recovery"))
        db.expire_all()
        rows = (
            (await db.execute(select(AlertEvent).where(AlertEvent.source == "zabbix_webhook")))
            .scalars()
            .all()
        )
        assert len(rows) == 1
        assert rows[0].status == "resolved" and rows[0].ends_at is not None

    async def test_matched_by_ip_too(self, app, db, intake):
        host = await create_host(db, hostname="other-name", ip="10.20.0.11")
        await _post(app, _load("problem"))
        row = (await db.execute(select(AlertEvent))).scalar_one()
        assert row.host_id == host.id

    async def test_update_records_nothing(self, app, db, intake):
        resp = await _post(app, _load("update"))
        assert resp.json()["recorded"] == 0
        assert (await db.execute(select(AlertEvent))).first() is None

    async def test_wrong_token(self, app, db, intake):
        resp = await _post(app, _load("problem"), token="nope")
        assert resp.status_code == 401
        assert (await db.execute(select(AlertEvent))).first() is None
