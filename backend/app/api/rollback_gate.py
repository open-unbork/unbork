"""Ask the run gate before a person reverts a VM (D-56 (a), PR-39).

Both ways a person rolls a host back to a snapshot ask the same question:
confirming a kept action rollback (``POST .../host-runs/{id}/rollback``)
and an assistant session's Roll back (``POST /api/ai/sessions/{id}/rollback``).
An extension's gate (Enterprise maintenance windows) may refuse or defer
it; either answer is audited and comes back as a 409, and nothing is
queued, so the person asks again later.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.logger import log_action
from app.run_gate import RunRequest, check_run


async def gate_rollback(
    db: AsyncSession,
    request: RunRequest,
    *,
    audit_prefix: str,
    entity_type: str,
    entity_id: int,
    after_state: dict[str, Any],
) -> None:
    """Return when the gates allow ``request``; otherwise write
    ``<audit_prefix>.gate_refuse`` or ``.gate_defer``, commit it and raise
    409 with the gate's reason."""
    verdict = await check_run(db, request)
    if verdict.allowed:
        return
    # Recorded like a refused sync or schedule fire: who tried to revert
    # which VM, and why the gate said no.
    await log_action(
        db,
        action=f"{audit_prefix}.gate_{verdict.outcome}",
        entity_type=entity_type,
        entity_id=entity_id,
        user_id=request.user_id,
        after_state={
            **after_state,
            "reason": verdict.reason,
            "retry_at": verdict.retry_at.isoformat() if verdict.retry_at else None,
        },
    )
    await db.commit()
    if verdict.outcome == "refuse":
        raise HTTPException(status_code=409, detail=f"Refused: {verdict.reason}")
    detail = f"Deferred: {verdict.reason}"
    if verdict.retry_at is not None:
        detail += f" (confirm again after {verdict.retry_at.isoformat()})"
    raise HTTPException(status_code=409, detail=detail)
