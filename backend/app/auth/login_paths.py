"""Paths that take a password from a browser that is not signed in yet.

Two middlewares treat these specially, and both must agree:

* ``CSRFMiddleware`` exempts them: before sign-in the browser has no CSRF
  cookie to echo, and a login form cannot be forged into doing harm.
* ``_LoginRateLimitMiddleware`` (``app.main``) throttles them per account,
  because each request can test a password.

An extension that adds a password login of its own (LDAP) registers its
endpoint here, from its ``register()``, so it gets both. Exact paths only:
put the provider in the query string (``/api/auth/ldap/login?provider=ad``),
not in the path, so a prefix never exempts more than one route.

Sign-in callback paths (PLUGIN_API 1.13) are the other kind: the path an
identity provider posts a sign-in response back to (a SAML assertion
consumer service). The browser arrives there from the provider's site
with no CSRF token, so ``CSRFMiddleware`` lets a **POST** to it through;
PUT, PATCH and DELETE stay guarded. It is deliberately not a password
login path: the response is a signed document, usually larger than the
login limiter's 8 KB cap, and it names no account to throttle on until it
is verified. The general API limit still applies. A path is one kind or
the other, never both.

A handler on a callback path is reachable cross-site without a token, so
it must:

* authenticate the request from its body alone, a signed response it
  verifies, and trust nothing else in the request;
* never act on the caller's session cookie (whoever is signed in, if
  anyone, says nothing about the response);
* bound the body it reads: Community sets no limit of its own here;
* answer with a redirect (``issue_session()`` then the app, or
  ``/login?sso_error=<code>``), never with data.

Part of the plugin contract versioned by ``app.auth.permissions.PLUGIN_API``.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: ``/api/auth/forgot-password`` takes no password but names an account
#: (``email``) and makes the server send it mail, so it gets the same
#: per-account budget. ``/api/auth/reset-password`` names no account; the
#: general API limiter covers it.
_CORE = ("/api/auth/jwt/login", "/api/auth/register", "/api/auth/forgot-password")

_paths: set[str] = set(_CORE)

#: Sign-in callback paths. Empty in Community.
_callback_paths: set[str] = set()


def _check_exact(path: str) -> None:
    if not path.startswith("/api/") or "?" in path or "{" in path:
        raise ValueError(f"login path must be an exact /api/ path, got {path!r}")


def register_password_login_path(path: str) -> None:
    """Treat *path* as a password login: CSRF-exempt and rate-limited."""
    _check_exact(path)
    if path in _callback_paths:
        raise ValueError(f"{path!r} is already a sign-in callback path")
    _paths.add(path)


def register_external_callback_path(path: str) -> None:
    """Let an identity provider POST a sign-in response to *path*.

    CSRF-exempt for POST only, and not in the login limiter. Read the rules
    for its handler in this module's docstring.
    """
    _check_exact(path)
    if path in _paths:
        raise ValueError(f"{path!r} is already a password login path")
    if path not in _callback_paths:
        _callback_paths.add(path)
        logger.info("Sign-in callback path registered, CSRF-exempt for POST: %s", path)


def is_external_callback_path(path: str) -> bool:
    return path in _callback_paths


def reset_external_callback_paths() -> None:
    """No callback paths, as in Community. For tests."""
    _callback_paths.clear()


def is_password_login_path(path: str) -> bool:
    return path in _paths


def reset_password_login_paths() -> None:
    """Back to the core paths only. For tests."""
    _paths.clear()
    _paths.update(_CORE)
