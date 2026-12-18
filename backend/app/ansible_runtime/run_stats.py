"""Structured results a pack's playbook hands back with ``set_stats`` (S-013).

ansible-runner puts the data set with ``ansible.builtin.set_stats`` (with
``per_host`` left at its default, false) on the ``playbook_on_stats`` event
as ``event_data["artifact_data"]``. Data set with ``per_host: true`` is in
no event, so a group-dispatch playbook that wants per-member results uses a
top-level ``per_host`` key instead: ``{"per_host": {"<inventory name>":
{...}}}``.

Pure: no DB, no I/O.
"""

from __future__ import annotations

import json
from typing import Any

#: Largest result stored for one host, as compact JSON. A bigger one is
#: replaced by a marker saying how big it was; the run is not affected.
MAX_RESULT_BYTES = 64 * 1024

#: The key a group-dispatch playbook keys per-member results under.
PER_HOST_KEY = "per_host"


def run_stats(events: Any) -> dict:
    """``artifact_data`` of the last ``playbook_on_stats`` event, or ``{}``."""
    stats: Any = {}
    try:
        for event in events or ():
            if event.get("event") == "playbook_on_stats":
                stats = (event.get("event_data") or {}).get("artifact_data") or {}
    except Exception:
        return {}
    return stats if isinstance(stats, dict) else {}


def bounded_results(data: Any) -> dict | None:
    """What to store: None for nothing (empty or not an object), the data
    itself, or a truncation marker when it is over ``MAX_RESULT_BYTES``."""
    if not isinstance(data, dict) or not data:
        return None
    try:
        encoded = json.dumps(data, separators=(",", ":"), default=str)
    except (TypeError, ValueError):
        return {"_unserialisable": True}
    size = len(encoded.encode())
    if size > MAX_RESULT_BYTES:
        return {"_truncated": True, "_bytes": size}
    # Round-trip so what is stored is plain JSON (``default=str`` above).
    return json.loads(encoded)


def run_level_results(stats: dict) -> dict | None:
    """A group run's own results: the stats without the ``per_host`` table.
    Stored once, on the run (PR-48), not copied onto every member."""
    return bounded_results({k: v for k, v in stats.items() if k != PER_HOST_KEY})


def own_results(stats: dict, inv_name: str) -> dict | None:
    """One group member's results: its entry in the ``per_host`` table, or
    None. The run-level data is on the run (:func:`run_level_results`)."""
    per_host = stats.get(PER_HOST_KEY)
    mine = per_host.get(inv_name) if isinstance(per_host, dict) else None
    return bounded_results(mine)
