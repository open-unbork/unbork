"""Alert sources: one registry, one intake (S-005).

A source only turns its sender's payload into :class:`NormalizedAlert`
rows and says how its requests are checked. Recording, deduplication,
host matching, notifications and the severity policy are the same for
every source and live elsewhere (:mod:`app.ai.alerts`,
``app.tasks.alert_handling``); :func:`ingest` is the one place a parsed
payload enters them.

A source with a ``webhook_slug`` is served at
``POST /api/webhooks/alerts/<slug>``. Every webhook source is behind the
source-address allowlist (``alerts.allowed_sources``). Unless it brings
its own checks, it uses the shared token (``alerts.webhook_token``) and,
when ``alerts.webhook_hmac_secret`` is set, the body signature (C-022).
``token_guarded`` says that the shared token is the only thing that
authenticates its sender: an alert from such a source may change a host
only when the token is long enough (``MIN_WEBHOOK_TOKEN_CHARS``).

An extension registers a source with :func:`register_alert_source`
(``PLUGIN_API`` 1.12).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.alerts.normalize import NormalizedAlert, normalize  # noqa: F401 - public for sources

logger = logging.getLogger(__name__)

#: ``alert_events.source`` is ``String(32)``.
MAX_KEY_LEN = 32


@dataclass(frozen=True)
class AlertSource:
    #: Stored in ``alert_events.source``.
    key: str
    #: Shown in the UI.
    label: str
    #: The payload (decoded JSON) → alerts. An empty list when nothing usable.
    parse: Callable[[Any], list[NormalizedAlert]]
    #: Path segment under ``/api/webhooks/alerts/``; None for a pulled source.
    webhook_slug: str | None = None
    #: Checked before the body is read. None: the shared token.
    authenticate: Callable[[Request], bool] | None = None
    #: Checked on the raw body. None: the shared signature, when one is set.
    verify_body: Callable[[Request, bytes], bool] | None = None
    #: True when only the shared token vouches for the sender.
    token_guarded: bool = True

    @property
    def webhook_path(self) -> str | None:
        return f"/api/webhooks/alerts/{self.webhook_slug}" if self.webhook_slug else None


@dataclass(frozen=True)
class IngestResult:
    recorded: int
    new_firing: int


_sources: dict[str, AlertSource] = {}


def register_alert_source(source: AlertSource) -> None:
    """Add *source*. A key or slug already taken raises ``ValueError``."""
    if not source.key or len(source.key) > MAX_KEY_LEN:
        raise ValueError(f"alert source key must be 1 to {MAX_KEY_LEN} characters")
    if source.key in _sources:
        raise ValueError(f"alert source {source.key!r} is already registered")
    if source.webhook_slug and alert_source_by_slug(source.webhook_slug) is not None:
        raise ValueError(f"alert webhook slug {source.webhook_slug!r} is already taken")
    _sources[source.key] = source


def get_alert_source(key: str | None) -> AlertSource | None:
    return _sources.get(key or "")


def alert_source_by_slug(slug: str) -> AlertSource | None:
    return next((s for s in _sources.values() if s.webhook_slug == slug), None)


def alert_sources() -> list[AlertSource]:
    return list(_sources.values())


def token_guarded(key: str | None) -> bool:
    """Whether alerts from *key* are vouched for by the shared token only.

    An unknown source (an extension uninstalled since) counts as guarded:
    the safe side, since it only ever withholds changes.
    """
    source = get_alert_source(key)
    return True if source is None else source.token_guarded


def reset_alert_sources() -> None:
    """Back to the built-in sources (tests)."""
    _sources.clear()
    _register_builtins()


async def ingest(db: AsyncSession, source: AlertSource, payload: Any) -> IngestResult:
    """Record what *source* parses out of *payload*, and set off handling.

    Each alert is upserted (deduplicated on fingerprint and start), a new
    firing one is notified and, after the commit, queued for
    ``app.tasks.alert_handling.handle_alert``, which applies the labels,
    the severity policy and the full-auto rules.
    """
    from app.ai.alerts import record  # noqa: PLC0415
    from app.notifications.service import notify_alert_fired  # noqa: PLC0415
    from app.tasks import celery_app  # noqa: PLC0415

    alerts = source.parse(payload)
    new_ids: list[int] = []
    for alert in alerts:
        event, created = await record(db, alert, source=source.key)
        if created and alert.is_firing:
            new_ids.append(event.id)
            await notify_alert_fired(db, event)
    await db.commit()
    for event_id in new_ids:
        celery_app.send_task(
            "app.tasks.alert_handling.handle_alert", kwargs={"alert_event_id": event_id}
        )
    return IngestResult(recorded=len(alerts), new_firing=len(new_ids))


# ── Built-in sources ────────────────────────────────────────────────────────

GRAFANA_WEBHOOK = "grafana_webhook"
ALERTMANAGER_POLL = "alertmanager_poll"
ZABBIX_WEBHOOK = "zabbix_webhook"


def _parse_grafana(payload: Any) -> list[NormalizedAlert]:
    from app.ai.alerts import from_grafana_webhook  # noqa: PLC0415

    return from_grafana_webhook(payload) if isinstance(payload, dict) else []


def _parse_alertmanager(payload: Any) -> list[NormalizedAlert]:
    from app.ai.alerts import from_alertmanager_v2  # noqa: PLC0415

    return from_alertmanager_v2(payload if isinstance(payload, list) else [])


def _parse_zabbix(payload: Any) -> list[NormalizedAlert]:
    from app.alerts.zabbix import from_zabbix_webhook  # noqa: PLC0415

    return from_zabbix_webhook(payload)


def _register_builtins() -> None:
    register_alert_source(
        AlertSource(
            key=GRAFANA_WEBHOOK,
            label="Grafana",
            webhook_slug="grafana",
            parse=_parse_grafana,
        )
    )
    register_alert_source(
        AlertSource(
            key=ALERTMANAGER_POLL,
            label="Alertmanager poll",
            parse=_parse_alertmanager,
            # Pulled by unbork from an address in its own settings; no
            # sender to vouch for.
            token_guarded=False,
        )
    )
    # C-046: the shared token, like Grafana.
    register_alert_source(
        AlertSource(
            key=ZABBIX_WEBHOOK,
            label="Zabbix",
            webhook_slug="zabbix",
            parse=_parse_zabbix,
        )
    )


_register_builtins()
