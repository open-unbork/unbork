"""Password reset by email: the message and its delivery (C-023).

``UserManager.forgot_password`` hands the work here and returns at once.
Everything that differs between "this address has an account" and "it
does not" happens in a background task: hashing the password fingerprint
into the token, reading the mail settings, talking to the SMTP server. The
HTTP answer is the same 202 either way, and it does not wait for any of
that, so neither its body nor its timing says whether the account exists.

The token is a live credential for one hour. It goes into the email and
nowhere else: not a log line, not the audit log, not the notification
outbox (which keeps bodies in the database). That is why this sends
directly instead of through ``notify()``.

The link is built from ``notifications.public_url`` and never from the
request's Host header: a forged Host would otherwise make the server mail
a real token to a link on someone else's site (see
``app.notifications.urls``).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import quote

from app.notifications.email import OutgoingEmail, SMTPConfig, describe, send

logger = logging.getLogger(__name__)

#: How long a link works. fastapi-users' default, set explicitly on the
#: manager so a library change cannot lengthen it unnoticed.
TOKEN_LIFETIME_SECONDS = 3600

SUBJECT = "Reset your unbork password"

#: Background sends still running. Held here so the event loop cannot
#: garbage-collect a task halfway through (it keeps only weak references).
_pending: set[asyncio.Task] = set()


@dataclass(frozen=True)
class MailSettings:
    config: SMTPConfig
    public_url: str


async def _mail_settings() -> MailSettings | None:
    """The SMTP transport and public URL, or ``None`` when either is missing.

    Opens its own session: this runs after the request that asked has
    finished, so the request's session is gone (or busy elsewhere).
    """
    from app.db import AsyncSessionLocal
    from app.notifications.service import is_usable, load_smtp, public_url, smtp_config

    async with AsyncSessionLocal() as db:
        row = await load_smtp(db)
        base = await public_url(db)
        if not is_usable(row) or not base:
            return None
        return MailSettings(
            config=await asyncio.to_thread(smtp_config, row),  # type: ignore[arg-type]
            public_url=base,
        )


def reset_link(public_url: str, token: str) -> str:
    """The page link, with the token in the fragment.

    A browser never sends the fragment to a server, so the token stays out
    of unbork's access log and any proxy's. In the query string, opening
    the link wrote a working reset credential to every log on the way.
    """
    return f"{public_url.rstrip('/')}/reset-password#token={quote(token, safe='')}"


def message(to: str, link: str) -> OutgoingEmail:
    minutes = TOKEN_LIFETIME_SECONDS // 60
    body = (
        "Someone asked to reset the password of the unbork account for this "
        "address.\n"
        "\n"
        "To choose a new password, open this link:\n"
        "\n"
        f"{link}\n"
        "\n"
        f"The link works once and for {minutes} minutes. Setting a new password "
        "signs the account out everywhere.\n"
        "\n"
        "If you did not ask for this, ignore this email: nothing changes until "
        "the link is used.\n"
    )
    return OutgoingEmail(to=to, subject=SUBJECT, body=body)


async def send_reset_link(user_id: int, to: str, token: str) -> None:
    """Email the link to ``to``. Logs, never raises, never logs the token."""
    try:
        mail = await _mail_settings()
    except Exception:  # noqa: BLE001 - a background task has nobody to raise to
        logger.exception("Password reset for user %d: could not read the mail settings.", user_id)
        return
    if mail is None:
        logger.warning(
            "Password reset for user %d not sent: SMTP or notifications.public_url "
            "is not configured.",
            user_id,
        )
        return
    email = message(to, reset_link(mail.public_url, token))
    try:
        results = await asyncio.to_thread(send, mail.config, [email])
    except Exception as exc:  # noqa: BLE001 - SMTPSendError and anything unforeseen
        logger.warning("Password reset email for user %d failed: %s", user_id, describe(exc))
        return
    if results and results[0]:
        logger.warning("Password reset email for user %d refused: %s", user_id, results[0])
    else:
        logger.info("Password reset email sent for user %d.", user_id)


def schedule(job: Callable[[], Awaitable[None]]) -> None:
    """Run ``job`` off the request path, keeping a reference until it ends."""

    async def _guarded() -> None:
        try:
            await job()
        except Exception:  # noqa: BLE001 - logged; the request has long returned
            logger.exception("Password reset job failed.")

    task = asyncio.create_task(_guarded())
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def drain() -> None:
    """Wait for every scheduled send. For tests."""
    while _pending:
        await asyncio.gather(*list(_pending))
