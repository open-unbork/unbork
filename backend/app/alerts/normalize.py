"""The shape every alert source produces (S-005).

A source's parser turns its sender's payload into :class:`NormalizedAlert`
rows with :func:`normalize`; recording, deduplication, host matching and
the severity policy (``app.ai.alerts``) never see the sender's format.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

#: Alertmanager renders "no end time" as year 1 rather than omitting the
#: field, and a naive parse turns that into a timestamp two thousand
#: years in the past sitting in a column that means "when this resolved".
_NULL_TIME_YEAR = 1


@dataclass
class NormalizedAlert:
    """One alert, in the shape unbork stores regardless of who sent it."""

    fingerprint: str
    alertname: str
    starts_at: datetime
    status: str = "firing"
    severity: str | None = None
    ends_at: datetime | None = None
    labels: dict[str, Any] = field(default_factory=dict)
    annotations: dict[str, Any] = field(default_factory=dict)

    @property
    def is_firing(self) -> bool:
        return self.status == "firing"


def _parse_time(raw: Any) -> datetime | None:
    """Parse an Alertmanager timestamp, treating year 1 as absent."""
    if not raw or not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.year <= _NULL_TIME_YEAR:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def compute_fingerprint(labels: dict[str, Any]) -> str:
    """A stable hash of the label set.

    Only used when the sender did not supply one. Alertmanager's own
    fingerprint is computed this way — from the sorted label set — so a
    unbork-computed one is stable across restarts and identical for the
    same alert, which is all the dedup key needs. It will not *match*
    Alertmanager's, so a single alert arriving once with a fingerprint and
    once without would deduplicate as two; in practice both producers
    supply one, and this exists so a hand-rolled webhook sender does not
    silently collapse every alert into a single row keyed on "".
    """
    canonical = "\n".join(f"{k}={labels[k]}" for k in sorted(labels))
    return hashlib.sha256(canonical.encode()).hexdigest()[:64]


def normalize(
    labels: dict[str, Any],
    annotations: dict[str, Any],
    *,
    status: str,
    starts_at: Any,
    ends_at: Any,
    fingerprint: str | None,
) -> NormalizedAlert | None:
    """One alert in unbork's shape, or ``None`` when it is unusable.

    The shared tail of every source's parser (``app.alerts.sources``): a
    source maps its sender's fields onto these arguments and gets the
    same fingerprinting, time parsing and severity handling as Grafana.
    """
    labels = {str(k): v for k, v in (labels or {}).items()}
    alertname = str(labels.get("alertname") or "").strip()
    if not alertname:
        # Without a name there is nothing to show an operator and nothing
        # to investigate. Dropping it beats storing a row called "".
        return None

    started = _parse_time(starts_at)
    if started is None:
        # Half the dedup key. An alert with no start time cannot be told
        # apart from the next firing of the same rule, so recording it
        # would corrupt the history of both.
        return None

    severity = labels.get("severity")
    return NormalizedAlert(
        fingerprint=str(fingerprint) if fingerprint else compute_fingerprint(labels),
        alertname=alertname[:255],
        starts_at=started,
        status="resolved" if status == "resolved" else "firing",
        severity=str(severity)[:32] if severity else None,
        ends_at=_parse_time(ends_at),
        labels=labels,
        annotations={str(k): v for k, v in (annotations or {}).items()},
    )
