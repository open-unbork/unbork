"""Zabbix alert intake (C-046): the ``zabbix_webhook`` source.

Zabbix sends problems through a webhook media type. unbork ships that
media type (``docs/examples/zabbix/unbork-media-type.yaml``); its script
posts one JSON object per notification to
``/api/webhooks/alerts/zabbix``, with the shared bearer token:

``event_id``, ``event_name``, ``nseverity`` (0 to 5), ``value`` ("1" a
problem, "0" its recovery), ``started`` and ``resolved`` (ISO 8601 UTC,
from ``{EVENT.TIMESTAMP}`` and ``{EVENT.RECOVERY.TIMESTAMP}``, so the
server's time zone never matters), ``host``, ``host_ip``, ``trigger_id``,
``tags`` (``[{"tag", "value"}]``), ``opdata``, ``url``, ``zabbix_url``
and ``update`` ("1" for an acknowledgement or comment, which records
nothing).

Problem and recovery carry the same event id and start, so the recovery
updates the problem's row. Event tags become labels, so a trigger tagged
``unbork_action`` or ``unbork_ai`` asks for what a Grafana label would;
the core labels (name, severity) are set after the tags, and tags that
name a host label are dropped, so only ``host`` and ``host_ip`` say which
host an event is about.
"""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from typing import Any

from app.ai.alerts import HOST_LABELS, UNBORK_HOSTNAME_LABEL
from app.alerts.normalize import NormalizedAlert, normalize

#: Labels a tag may not set: they decide which host the alert is about.
_RESERVED_TAGS = frozenset({UNBORK_HOSTNAME_LABEL, *HOST_LABELS, "zabbix_trigger_id"})

#: Zabbix severity number → (unbork severity, Zabbix name).
SEVERITIES: dict[int, tuple[str, str]] = {
    0: ("info", "Not classified"),
    1: ("info", "Information"),
    2: ("warning", "Warning"),
    3: ("warning", "Average"),
    4: ("critical", "High"),
    5: ("critical", "Disaster"),
}


def _iso(raw: Any) -> str | None:
    """An ISO string, or epoch seconds turned into one; None when absent
    or out of range."""
    if raw in (None, "", "0", 0):
        return None
    if isinstance(raw, int | float) or (isinstance(raw, str) and raw.isdigit()):
        try:
            return datetime.fromtimestamp(int(raw), UTC).isoformat()
        except (OverflowError, OSError, ValueError):
            return None
    return str(raw)


def fingerprint(zabbix_url: str, event_id: str) -> str:
    """Per server and event, so two Zabbix servers cannot collide."""
    digest = hashlib.sha256(f"{zabbix_url}:{event_id}".encode()).hexdigest()
    return f"zabbix:{digest}"


def from_zabbix_webhook(payload: Any) -> list[NormalizedAlert]:
    if not isinstance(payload, dict):
        return []
    if str(payload.get("update") or "0") == "1":
        return []  # an acknowledgement or a comment, not a state change
    event_id = str(payload.get("event_id") or "").strip()
    name = str(payload.get("event_name") or "").strip()
    started = _iso(payload.get("started"))
    if not event_id or not name or not started:
        return []

    try:
        nseverity = int(payload.get("nseverity") or 0)
    except (TypeError, ValueError):
        nseverity = 0
    severity, zabbix_name = SEVERITIES.get(nseverity, SEVERITIES[0])

    labels: dict[str, Any] = {}
    tags = payload.get("tags")
    for tag in tags if isinstance(tags, list) else []:
        if isinstance(tag, dict) and tag.get("tag") and str(tag["tag"]) not in _RESERVED_TAGS:
            labels[str(tag["tag"])] = str(tag.get("value") or "")
    labels.update(
        {
            "alertname": name[:255],
            "severity": severity,
            "zabbix_severity": zabbix_name,
            "zabbix_event_id": event_id,
        }
    )
    if payload.get("trigger_id"):
        labels["zabbix_trigger_id"] = str(payload["trigger_id"])
    if payload.get("host"):
        labels["hostname"] = str(payload["host"])
    if payload.get("host_ip"):
        labels["instance"] = str(payload["host_ip"])

    annotations = {
        k: v
        for k, v in {
            "summary": name,
            "description": payload.get("opdata") or None,
            "url": payload.get("url") or None,
        }.items()
        if v
    }
    alert = normalize(
        labels,
        annotations,
        status="resolved" if str(payload.get("value")) == "0" else "firing",
        starts_at=started,
        ends_at=_iso(payload.get("resolved")),
        fingerprint=fingerprint(str(payload.get("zabbix_url") or ""), event_id),
    )
    return [alert] if alert else []
