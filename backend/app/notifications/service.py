"""Queue notifications, and say what each event's message is.

:func:`notify` is the only way in. It writes outbox rows inside the
caller's transaction — inside a savepoint, so a failure here can never
roll back the alert or approval that caused it — and returns. Sending is
``app.tasks.notifications``' job.

Every value that came from outside unbork's own code — alert labels and
annotations, commands the model proposed, its stated reasons, report text
— goes through :func:`clean` before it lands in a message. An email is
stored in places unbork does not control, so it gets the same credential
redaction the AI transcript does, and none of it can carry a control
character into a mail client.
"""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.redaction import redact
from app.notifications.email import SMTPConfig
from app.notifications.events import EVENT_KEYS
from app.notifications.models import (
    SMTP_SETTINGS_ID,
    Notification,
    NotificationSubscription,
    SMTPSettings,
)

logger = logging.getLogger(__name__)

SUBJECT_PREFIX = "[unbork]"

# C0 control characters except tab and newline, and DEL.
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def clean(value: Any, limit: int = 500) -> str:
    """Make one externally-sourced value safe to put in a message."""
    text = _CONTROL.sub("", redact(str(value)))
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def one_line(value: Any, limit: int = 120) -> str:
    return " ".join(clean(value, limit * 2).split())[:limit]


# ---------------------------------------------------------------------------
# SMTP settings
# ---------------------------------------------------------------------------


async def load_smtp(db: AsyncSession) -> SMTPSettings | None:
    return await db.get(SMTPSettings, SMTP_SETTINGS_ID)


def is_usable(row: SMTPSettings | None) -> bool:
    """Switched on and complete enough to try a send."""
    return bool(row and row.enabled and row.host and row.from_address)


def smtp_config(row: SMTPSettings, *, password: str | None = None) -> SMTPConfig:
    """The transport settings for ``row``, decrypting its password.

    ``password`` overrides the stored one — the test button sends with a
    draft the operator has not saved yet.
    """
    if password is None and row.encrypted_password:
        from app.crypto import decrypt_ssh_key, get_master_key

        password = decrypt_ssh_key(row.encrypted_password, get_master_key())
    return SMTPConfig(
        host=row.host,
        port=row.port,
        tls_mode=row.tls_mode,
        username=row.username or None,
        password=password,
        from_address=row.from_address,
    )


async def public_url(db: AsyncSession) -> str:
    from app.settings_service import get_setting_typed

    return str(await get_setting_typed("notifications.public_url", db)).rstrip("/")


# ---------------------------------------------------------------------------
# Queueing
# ---------------------------------------------------------------------------


async def notify(
    db: AsyncSession,
    event_type: str,
    *,
    subject: str,
    body: str,
    link_path: str | None = None,
    dedupe_key: str | None = None,
) -> int:
    """Queue one message per subscriber to ``event_type``. Returns how many.

    Does nothing while email is off: switching it on later must not
    deliver a backlog of alerts that stopped mattering hours ago.

    Never raises for anything that can go wrong at run time. The callers
    are alert intake, the approval gate and the session runner, and none
    of them should fail because a notification could not be queued — the
    savepoint keeps a failure here out of their transaction, and the log
    says what went wrong. An unknown ``event_type`` does raise: that is a
    typo in unbork's code, and a test should catch it, not a log line.
    """
    if event_type not in EVENT_KEYS:
        raise ValueError(f"unknown notification event {event_type!r}")
    try:
        async with db.begin_nested():
            if not is_usable(await load_smtp(db)):
                return 0
            from app.models.user import User

            recipients = (
                await db.execute(
                    select(User.id, User.email)
                    .join(NotificationSubscription, NotificationSubscription.user_id == User.id)
                    .where(
                        NotificationSubscription.event_type == event_type,
                        NotificationSubscription.channel == "email",
                        User.is_active.is_(True),
                    )
                )
            ).all()
            if not recipients:
                return 0

            now = datetime.now(UTC)
            full_subject = f"{SUBJECT_PREFIX} {subject}"
            await db.execute(
                pg_insert(Notification)
                .values(
                    [
                        {
                            "event_type": event_type,
                            "channel": "email",
                            "user_id": user_id,
                            "recipient": email,
                            "subject": full_subject[:300],
                            "body": body,
                            "link_path": link_path,
                            "dedupe_key": dedupe_key,
                            "status": "pending",
                            "attempts": 0,
                            "next_attempt_at": now,
                            "created_at": now,
                        }
                        for user_id, email in recipients
                    ]
                )
                .on_conflict_do_nothing(constraint="uq_notifications_user_dedupe")
            )
            return len(recipients)
    except Exception:
        logger.exception("notifications: could not queue %s", event_type)
        return 0


# ---------------------------------------------------------------------------
# What each event says
# ---------------------------------------------------------------------------


async def _hostname(db: AsyncSession, host_id: int | None) -> str | None:
    if host_id is None:
        return None
    from app.models.host import Host

    return (await db.execute(select(Host.hostname).where(Host.id == host_id))).scalar_one_or_none()


def _when(moment: datetime | None) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC") if moment else "unknown"


def _pairs(mapping: dict | None, *, skip: tuple[str, ...] = ()) -> str:
    rows = [
        f"  {one_line(key, 60)}: {one_line(value, 200)}"
        for key, value in sorted((mapping or {}).items())
        if key not in skip
    ]
    return "\n".join(rows) or "  (none)"


async def notify_alert_fired(db: AsyncSession, event: Any) -> int:
    """A new firing alert was recorded."""
    host = await _hostname(db, event.host_id)
    severity = one_line(event.severity, 32) if event.severity else "no severity"
    where = f" on {host}" if host else ""
    annotations = event.annotations or {}

    lines = [
        "An alert is firing.",
        "",
        f"Alert:     {one_line(event.alertname)}",
        f"Severity:  {severity}",
        f"Host:      {host or 'not a host unbork manages'}",
        f"Started:   {_when(event.starts_at)}",
    ]
    for key in ("summary", "description"):
        if annotations.get(key):
            lines += ["", f"{key.capitalize()}:", clean(annotations[key], 1000)]
    lines += ["", "Labels:", _pairs(event.labels, skip=("alertname",))]
    lines += [
        "",
        "The labels and annotations above come from the monitoring system, not from unbork.",
    ]
    return await notify(
        db,
        "alert_fired",
        subject=f"Firing: {one_line(event.alertname, 80)} ({severity}){where}",
        body="\n".join(lines),
        link_path="/alerts",
        dedupe_key=f"alert_fired:{event.id}",
    )


async def _approval_lines(db: AsyncSession, approval: Any) -> tuple[list[str], str, str]:
    """The shared description of one request: lines, host label, command."""
    from app.ai.models import AISession

    session = await db.get(AISession, approval.session_id)
    host = await _hostname(db, approval.target_host_id) or "no host"
    command = clean(approval.command_preview, 1000)
    lines = [
        f"Session:   {one_line(session.title if session else '', 120) or 'untitled'} "
        f"(#{approval.session_id})",
        f"Host:      {host}",
        f"Command:   {command}",
    ]
    if approval.summary:
        lines.append(f"Why:       {clean(approval.summary, 600)}")
    if approval.reason:
        lines.append(f"Change because: {clean(approval.reason, 300)}")
    return lines, host, command


_DECIDE_IN_UI = (
    "Approve or reject it in unbork, signed in. Nothing in this email can approve it: "
    "a link that ran a root command would make this inbox a credential."
)


async def notify_approval_requested(db: AsyncSession, approval: Any) -> int:
    lines, host, command = await _approval_lines(db, approval)
    body = "\n".join(
        [
            "The assistant wants to change a host and is waiting for a decision.",
            "",
            *lines,
            f"Expires:   {_when(approval.expires_at)}",
            "",
            _DECIDE_IN_UI,
        ]
    )
    return await notify(
        db,
        "approval_requested",
        subject=f"Approval needed on {host}: {one_line(command, 80)}",
        body=body,
        link_path=f"/assistant?session={approval.session_id}",
        dedupe_key=f"approval_requested:{approval.id}",
    )


async def notify_approval_expiring(db: AsyncSession, approval: Any) -> int:
    lines, host, command = await _approval_lines(db, approval)
    body = "\n".join(
        [
            f"This change is still waiting for a decision, and the request expires at "
            f"{_when(approval.expires_at)}. After that the session finishes without it.",
            "",
            *lines,
            "",
            _DECIDE_IN_UI,
        ]
    )
    return await notify(
        db,
        "approval_expiring",
        subject=f"Approval expires soon on {host}: {one_line(command, 80)}",
        body=body,
        link_path=f"/assistant?session={approval.session_id}",
        dedupe_key=f"approval_expiring:{approval.id}",
    )


async def notify_approval_expired(db: AsyncSession, approval: Any) -> int:
    lines, host, command = await _approval_lines(db, approval)
    body = "\n".join(
        [
            "Nobody decided on this change in time, so the request expired. The session "
            "continues without it and writes up what it found.",
            "",
            *lines,
        ]
    )
    return await notify(
        db,
        "approval_expired",
        subject=f"Approval expired on {host}: {one_line(command, 80)}",
        body=body,
        link_path=f"/assistant?session={approval.session_id}",
        dedupe_key=f"approval_expired:{approval.id}",
    )


async def scan_expiring_approvals(db: AsyncSession, now: datetime | None = None) -> int:
    """Queue a warning for each pending request inside the warning window.

    Run on every delivery tick. The dedupe key makes repeats free, so the
    scan does not need to remember what it already warned about.
    """
    from app.ai.models import AIApprovalRequest
    from app.settings_service import get_setting_typed

    hours = int(await get_setting_typed("notifications.approval_expiry_warning_hours", db))
    if hours <= 0:
        return 0
    now = now or datetime.now(UTC)
    due = (
        (
            await db.execute(
                select(AIApprovalRequest).where(
                    AIApprovalRequest.status == "pending",
                    AIApprovalRequest.expires_at.is_not(None),
                    AIApprovalRequest.expires_at > now,
                    AIApprovalRequest.expires_at <= now + timedelta(hours=hours),
                )
            )
        )
        .scalars()
        .all()
    )
    queued = 0
    for approval in due:
        queued += await notify_approval_expiring(db, approval)
    return queued


async def notify_remediation(db: AsyncSession, session: Any) -> int:
    """A full-auto alert session finished, having changed its host.

    Sent whatever the outcome, because the change happened whatever the
    outcome: a session that restarted a service and then hit its time
    limit still restarted the service. Nothing is sent for one that
    changed nothing — the alert email already said the alert fired.
    """
    from app.ai.models import AIToolCall, AlertEvent

    changes = (
        (
            await db.execute(
                select(AIToolCall)
                .where(
                    AIToolCall.session_id == session.id,
                    AIToolCall.classification == "mutating",
                    AIToolCall.status.in_(("executed", "error")),
                )
                .order_by(AIToolCall.id)
            )
        )
        .scalars()
        .all()
    )
    if not changes:
        return 0

    event = await db.get(AlertEvent, session.alert_event_id) if session.alert_event_id else None
    alertname = one_line(event.alertname, 80) if event else "an alert"
    host = await _hostname(db, (session.target_host_ids or [None])[0]) or "its host"

    lines = [
        f"A full-auto investigation of {alertname} changed {host} with nobody approving it.",
        "",
        f"Session:   #{session.id}, {session.status}"
        + (
            f" (stopped: {one_line(session.stopped_reason, 100)})" if session.stopped_reason else ""
        ),
        "",
        "What ran:",
    ]
    for call in changes:
        command = clean((call.arguments or {}).get("command", call.tool_name), 400)
        outcome = "ok" if call.status == "executed" else "failed"
        lines.append(f"  - {command}  [{outcome}: {one_line(call.result_summary or '', 120)}]")
        lines.append(
            f"    snapshot before it: {call.snapshot_name}"
            if call.snapshot_name
            else "    no snapshot was taken before it"
        )
    if session.report_markdown:
        lines += ["", "Its report opens:", clean(session.report_markdown, 1200)]
    elif session.error_message:
        lines += ["", f"It failed: {clean(session.error_message, 600)}"]

    return await notify(
        db,
        "alert_remediation",
        subject=f"Automatic fix on {host}: {alertname}",
        body="\n".join(lines),
        link_path=f"/assistant?session={session.id}",
        dedupe_key=f"alert_remediation:{session.id}:{len(changes)}",
    )


#: How each outcome reads in a message. Kept beside the subjects below so
#: the two cannot drift.
_REMEDIATION_LABEL = {
    "fixed": "fixed",
    "not_effective": "not effective — the alert is still firing",
    "made_worse": "made the host worse",
    "unchecked": "not checked",
}


async def notify_remediation_checked(
    db: AsyncSession, event: Any, session: Any | None, rollback: Any | None = None
) -> int:
    """What unbork found when it checked an automatic fix afterwards.

    The second message about one fix: :func:`notify_remediation` said what
    ran, this says whether it worked and what unbork did about it if not.
    Sent for every outcome — "it worked" is the message that lets someone
    stop wondering — under the same subscription, since anyone who wants
    to know a host was changed unattended wants to know how that went.
    """
    outcome = event.remediation_outcome or "unchecked"
    alertname = one_line(event.alertname, 80)
    host = await _hostname(db, event.host_id) or "its host"
    rolled_back = rollback is not None and rollback.status == "succeeded"

    if outcome == "fixed":
        subject = f"Automatic fix worked on {host}: {alertname}"
    elif outcome == "not_effective":
        subject = f"Automatic fix did not clear {alertname} on {host}"
    elif outcome == "made_worse" and rolled_back:
        subject = f"Rolled back {host}: the automatic fix for {alertname} made it worse"
    elif outcome == "made_worse":
        subject = f"Automatic fix made {host} worse and was not rolled back: {alertname}"
    else:
        subject = f"Automatic fix on {host} was not checked: {alertname}"

    lines = [
        f"unbork checked the automatic fix for {alertname} on {host}.",
        "",
        f"Outcome:   {_REMEDIATION_LABEL.get(outcome, outcome)}",
    ]
    if session is not None:
        lines.append(f"Session:   #{session.id}")
    if event.remediation_detail:
        lines += ["", clean(event.remediation_detail, 1500)]
    if rollback is not None:
        lines += [
            "",
            f"Rollback:  {rollback.status}"
            + (f", to {rollback.snapshot_name}" if rollback.snapshot_name else ""),
        ]
        if rollback.detail:
            lines.append(clean(rollback.detail, 1500))
    if outcome == "not_effective":
        lines += [
            "",
            "A fix that only failed is not rolled back automatically. The session has a "
            "Roll back button if you want the host as it was before the fix.",
        ]

    return await notify(
        db,
        "alert_remediation",
        subject=subject,
        body="\n".join(lines),
        link_path=f"/assistant?session={session.id}" if session is not None else "/alerts",
        dedupe_key=(
            f"alert_remediation_checked:{event.id}:{outcome}:"
            f"{rollback.status if rollback is not None else '-'}"
        ),
    )


_ACTION_VERDICT = {
    "fixed": "fixed: the alert resolved",
    "not_effective": "did not fix it: the run succeeded and the alert is still firing",
    "run_failed": "failed: the run did not succeed",
}


async def notify_alert_action(
    db: AsyncSession,
    dispatch: Any,
    run: Any | None,
    event: Any | None,
    *,
    host: str,
    handed_to_ai: bool,
) -> int:
    """How an action an alert set off went, once unbork has judged it.

    One message per run, sent for every outcome: "it worked" is what lets
    someone stop wondering whether the 3 a.m. alert needs them.
    """
    from app.actions.registry import ACTION_REGISTRY

    verdict = dispatch.check_outcome or "run_failed"
    alertname = one_line(event.alertname, 80) if event is not None else "an alert"
    action = ACTION_REGISTRY.get(dispatch.action_key)
    name = one_line(action.name if action else dispatch.action_key, 80)

    if verdict == "fixed":
        subject = f"{name} fixed {alertname} on {host}"
    elif verdict == "not_effective":
        subject = f"{name} did not clear {alertname} on {host}"
    else:
        subject = f"{name} failed on {host} for {alertname}"

    lines = [
        f"{alertname} fired on {host}, and unbork ran {name}, as its unbork_action label asked.",
        "",
        f"Action:    {one_line(dispatch.action_key, 64)}",
        f"Run:       #{run.id}, {run.status}" if run is not None else "Run:       deleted",
        f"Outcome:   {_ACTION_VERDICT.get(verdict, verdict)}",
    ]
    if run is not None and run.error_message:
        lines += ["", clean(run.error_message, 1000)]
    if verdict != "fixed":
        lines += [
            "",
            "The alert has been handed to the AI. Whether it investigates depends on the AI "
            "settings; the Alerts page shows what it did."
            if handed_to_ai
            else "Nothing more will happen on its own: the alert is not labelled unbork_ai or "
            "unbork_ai_automate, or it already has an investigation or has resolved.",
        ]
    return await notify(
        db,
        "alert_action",
        subject=subject,
        body="\n".join(lines),
        link_path=f"/actions/runs/{run.id}" if run is not None else "/alerts",
        dedupe_key=f"alert_action:{dispatch.id}:{verdict}",
    )


#: Failed hosts named in one ``action_run_failed`` message; the rest are counted.
_FAILED_HOSTS_SHOWN = 10


async def notify_action_run_failed(db: AsyncSession, run: Any) -> int:
    """One message when an action run ends ``failed`` or ``partial`` (C-012).

    Names the action, the target, how the run was started and up to ten
    failed hosts with a reason each, and every host whose rollback was kept
    for a person to confirm (C-004). Nothing for any other status.
    """
    from sqlalchemy import case, func  # noqa: PLC0415

    from app.actions.registry import ACTION_REGISTRY  # noqa: PLC0415
    from app.actions.rollback_policy import (  # noqa: PLC0415
        AWAITING_CONFIRMATION,
        ROLLBACK_FAILED,
        ROLLED_BACK,
    )
    from app.ai.run_log import FAILURE_WINDOW_SQL, failure_reason  # noqa: PLC0415
    from app.models.action_run import ActionHostRun  # noqa: PLC0415
    from app.models.scheduled_action import ScheduledAction  # noqa: PLC0415

    if run is None or run.status not in ("failed", "partial"):
        return 0

    rows = (
        await db.execute(
            select(
                ActionHostRun.hostname,
                ActionHostRun.status,
                ActionHostRun.error_message,
                ActionHostRun.rollback_state,
                ActionHostRun.unquiesce_owed,
                # Only a failed row's output is read: the regex over every
                # host's output (up to a megabyte each) cost a 500-host run
                # half a gigabyte of scanning for ten lines.
                case(
                    (
                        ActionHostRun.status == "failed",
                        func.substring(ActionHostRun.output, FAILURE_WINDOW_SQL),
                    ),
                    else_=None,
                ),
            )
            .where(ActionHostRun.action_run_id == run.id)
            .order_by(ActionHostRun.hostname, ActionHostRun.id)
        )
    ).all()
    total = len(rows)
    failed = [r for r in rows if r[1] == "failed"]

    action = ACTION_REGISTRY.get(run.action_key)
    name = one_line(action.name if action else run.action_key, 80)
    target = one_line(run.target_label or "its target", 80)
    if run.status == "partial":
        subject = f"{name} partly failed on {target} ({len(failed)} of {total} hosts)"
    else:
        subject = f"{name} failed on {target}"
    if run.scheduled_action_id is not None:
        subject += " (scheduled)"

    if run.scheduled_action_id is not None:
        schedule = await db.get(ScheduledAction, run.scheduled_action_id)
        started_by = (
            f"by schedule #{schedule.id} ({one_line(schedule.schedule_cron, 40)})"
            if schedule is not None
            else "by a schedule that has since been deleted"
        )
    elif getattr(run, "alert_event_id", None) is not None:
        started_by = "by an alert"
    else:
        started_by = "by hand"

    lines = [
        f"Action:    {one_line(run.action_key, 64)}",
        f"Target:    {target}",
        f"Started:   {started_by}",
        f"Status:    {run.status}" + (f", {len(failed)} of {total} hosts failed" if total else ""),
        f"Began:     {_when(run.started_at)}",
        f"Ended:     {_when(run.finished_at)}",
    ]
    if run.error_message:
        lines += ["", clean(run.error_message, 1000)]
    if failed:
        lines += ["", "Failed hosts:"]
        for hostname, _status, error, _state, _owed, window in failed[:_FAILED_HOSTS_SHOWN]:
            reason = failure_reason(window) or error or "no reason recorded"
            lines.append(f"  {one_line(hostname or 'deleted host', 80)}: {one_line(reason, 200)}")
        if len(failed) > _FAILED_HOSTS_SHOWN:
            lines.append(f"  and {len(failed) - _FAILED_HOSTS_SHOWN} more")

    rollback_lines: list[str] = []
    for hostname, _status, _error, state, owed, _window in rows:
        host = one_line(hostname or "deleted host", 80)
        if state == AWAITING_CONFIRMATION:
            closed = " It is closed to users until then." if owed else ""
            rollback_lines.append(
                f"  {host}: the rollback waits for a person to confirm or decline it on the "
                f"run page; its snapshot is kept.{closed}"
            )
        elif state == ROLLED_BACK:
            rollback_lines.append(f"  {host}: rolled back to its pre-run snapshot.")
        elif state == ROLLBACK_FAILED:
            rollback_lines.append(f"  {host}: the rollback failed; check the host.")
    if rollback_lines:
        shown = rollback_lines[:_FAILED_HOSTS_SHOWN]
        if len(rollback_lines) > _FAILED_HOSTS_SHOWN:
            shown.append(f"  and {len(rollback_lines) - _FAILED_HOSTS_SHOWN} more on the run page")
        lines += ["", "Rollbacks:", *shown]

    return await notify(
        db,
        "action_run_failed",
        subject=subject,
        body="\n".join(lines),
        link_path=f"/actions/runs/{run.id}",
        dedupe_key=f"action_run_failed:{run.id}",
    )


async def notify_if_run_failed(
    db: AsyncSession, action_run_id: int, *, commit: bool = True
) -> None:
    """Load the run and send ``action_run_failed`` if it failed. Never raises.

    For task code at a run's terminal point, after the run's status is
    committed: one line, no model imports. The dedupe key makes a second
    call for the same run harmless.
    """
    try:
        from app.models.action_run import ActionRun  # noqa: PLC0415

        run = await db.get(ActionRun, action_run_id, populate_existing=True)
        if await notify_action_run_failed(db, run) and commit:
            await db.commit()
    except Exception:
        logger.exception("notifications: action_run_failed for run %s", action_run_id)


# ---------------------------------------------------------------------------
# Sync failures, drift and certificate expiry (C-013)
# ---------------------------------------------------------------------------


async def notify_sync_failed(
    db: AsyncSession, job: Any, *, module_outcomes: dict[str, str] | None = None
) -> int:
    """One message when a sync job ends ``failed``. Never raises.

    Called from ``_finalise_run``, which every failure of a sync that ran
    goes through, before its commit; ``sync_failed:<job id>`` dedupes a
    second call. A sync refused before it started (a protected host, a run
    gate) is not notified: nothing ran."""
    try:
        hostname = await _hostname(db, job.host_id) or f"host {job.host_id}"
        failed = sorted(
            (m, o) for m, o in (module_outcomes or {}).items() if o not in ("in_sync", "no_tasks")
        )
        lines = [
            f"Host:      {one_line(hostname, 80)}",
            f"Sync job:  #{job.id}",
            f"Ended:     {_when(job.completed_at)}",
        ]
        if failed:
            lines += ["", "Modules in error:"]
            lines += [f"  {one_line(m, 40)}: {one_line(o, 80)}" for m, o in failed]
        if job.error_message:
            lines += ["", clean(job.error_message, 1000)]
        return await notify(
            db,
            "sync_failed",
            subject=f"Sync failed on {one_line(hostname, 80)}",
            body="\n".join(lines),
            link_path=f"/hosts/{job.host_id}",
            dedupe_key=f"sync_failed:{job.id}",
        )
    except Exception:
        logger.exception("notifications: sync_failed for job %s", getattr(job, "id", None))
        return 0


async def notify_drift_detected(
    db: AsyncSession,
    host_id: int,
    hostname: str,
    module_type: str,
    *,
    now: datetime | None = None,
) -> int:
    """One message when a drift check finds a module newly ``out_of_sync``.

    Deduped per host, module and UTC day, so a host flapping in and out of
    sync mails at most once a day per module."""
    now = now or datetime.now(UTC)
    host = one_line(hostname, 80)
    module = one_line(module_type, 40)
    lines = [
        f"Host:      {host}",
        f"Module:    {module}",
        f"Checked:   {_when(now)}",
        "",
        "The host no longer matches its desired state for this module. "
        "A sync puts it back; the Drift page shows what differs.",
    ]
    return await notify(
        db,
        "drift_detected",
        subject=f"Drift on {host}: {module}",
        body="\n".join(lines),
        link_path="/drift",
        dedupe_key=f"drift:{host_id}:{module_type}:{now.astimezone(UTC):%Y-%m-%d}",
    )


#: Days before ``not_after`` at which a certificate notifies; 0 is expiry.
CA_CERT_THRESHOLDS = (30, 7, 1, 0)


async def scan_expiring_ca_certs(db: AsyncSession, now: datetime | None = None) -> int:
    """Queue ``ca_cert_expiring`` for each managed CA certificate that
    crossed a threshold in the last 24 hours. Returns how many messages.

    The 24-hour window, not only the dedupe key, stops a repeat: a sent
    row is pruned after the run retention, and the key with it."""
    from datetime import timedelta  # noqa: PLC0415

    from app.ca_certs.models import CACertRule, CertState  # noqa: PLC0415
    from app.models.host_group import HostGroup  # noqa: PLC0415

    now = now or datetime.now(UTC)
    if not is_usable(await load_smtp(db)):
        return 0
    rules = (
        (
            await db.execute(
                select(CACertRule).where(
                    CACertRule.state == CertState.present,
                    CACertRule.not_after.is_not(None),
                    CACertRule.not_after > now - timedelta(days=1),
                    CACertRule.not_after <= now + timedelta(days=max(CA_CERT_THRESHOLDS) + 1),
                )
            )
        )
        .scalars()
        .all()
    )
    sent = 0
    for rule in rules:
        for days in CA_CERT_THRESHOLDS:
            start = rule.not_after - timedelta(days=days)
            if not (start <= now < start + timedelta(hours=24)):
                continue
            if rule.group_id is not None:
                group = await db.get(HostGroup, rule.group_id)
                scope = f"group {one_line(group.name if group else rule.group_id, 80)}"
                link = f"/groups/{rule.group_id}?tab=config&module=ca-certs"
            else:
                host = await _hostname(db, rule.host_id) or f"host {rule.host_id}"
                scope = f"host {one_line(host, 80)}"
                link = f"/hosts/{rule.host_id}?tab=ca-certs"
            name = one_line(rule.name, 80)
            subject = f"{name} has expired" if days == 0 else f"{name} expires in {days} days"
            lines = [
                f"Certificate: {name}",
                f"Subject:     {one_line(rule.subject or 'unknown', 200)}",
                f"Issuer:      {one_line(rule.issuer or 'unknown', 200)}",
                f"SHA-256:     {one_line(rule.fingerprint_sha256, 100)}",
                f"Expires:     {_when(rule.not_after)}",
                f"Assigned to: {scope}",
            ]
            sent += await notify(
                db,
                "ca_cert_expiring",
                subject=subject,
                body="\n".join(lines),
                link_path=link,
                # The expiry date is in the key: a certificate replaced in place
                # reaches the same threshold again and is told again.
                dedupe_key=f"ca_cert:{rule.id}:{rule.not_after:%Y%m%d}:{days}",
            )
    return sent
