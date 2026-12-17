"""How an alert webhook sender is checked (C-022), shared by every source.

The source address allowlist applies to every alert webhook. The shared
token and the optional body signature are what a source uses unless it
brings its own check (``AlertSource.authenticate`` / ``verify_body`` in
:mod:`app.alerts.sources`).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import time

from fastapi import Request

from app.config import settings


def shared_token_valid(request: Request) -> bool:
    """Constant-time check of the shared alert-webhook token.

    Grafana contact points can send either an ``Authorization: Bearer``
    header or HTTP basic auth; both are accepted, because which one is
    available depends on the Grafana version and how the contact point
    was created. An unset token refuses everything — see
    :class:`app.config.AlertsConfig`.
    """
    expected = settings.alerts.webhook_token
    if not expected:
        return False

    header = request.headers.get("Authorization") or ""
    if header.startswith("Bearer "):
        return hmac.compare_digest(expected, header[len("Bearer ") :])
    if header.startswith("Basic "):
        try:
            decoded = base64.b64decode(header[len("Basic ") :]).decode()
        except Exception:
            return False
        # Grafana sends user:password; the token may be either half, so
        # that an operator can put it wherever their contact-point form
        # makes available.
        user, _, password = decoded.partition(":")
        return hmac.compare_digest(expected, password) or hmac.compare_digest(expected, user)
    return False


def source_allowed(client_ip: str) -> bool:
    """Whether ``client_ip`` is in ``alerts.allowed_sources`` (empty: any)."""
    allowed = settings.alerts.allowed_sources
    if not allowed:
        return True
    try:
        address = ipaddress.ip_address(client_ip)
    except ValueError:
        return False
    # A dual-stack listener sees IPv4 clients as ::ffff:a.b.c.d.
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    return any(address in ipaddress.ip_network(entry, strict=False) for entry in allowed)


def signature_valid(request: Request, body: bytes) -> bool:
    """Check the HMAC-SHA256 of ``body`` the way a Grafana webhook contact
    point with HMAC signing computes it (grafana/alerting ``http/hmac.go``):
    hex-encoded, over ``<timestamp>:<body>`` when a timestamp header is
    configured and over the body alone otherwise."""
    cfg = settings.alerts
    signature = request.headers.get(cfg.webhook_hmac_header) or ""
    if not signature:
        return False
    signed = body
    if cfg.webhook_hmac_timestamp_header:
        stamp = (request.headers.get(cfg.webhook_hmac_timestamp_header) or "").strip()
        if not (stamp.isascii() and stamp.isdigit()):
            return False
        if abs(time.time() - int(stamp)) > cfg.webhook_hmac_max_skew_seconds:
            return False
        signed = stamp.encode() + b":" + body
    expected = hmac.new(cfg.webhook_hmac_secret.encode(), signed, hashlib.sha256).hexdigest()
    # Bytes, not str: compare_digest refuses a str with non-ASCII in it,
    # and a header can carry any latin-1 character.
    given = signature.strip().lower().encode("latin-1", errors="replace")
    return hmac.compare_digest(expected.encode(), given)
