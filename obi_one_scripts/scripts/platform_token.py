"""The platform access token used for obi-one and launch-system calls.

launch-system, when a job is submitted, asks auth-manager for a refresh token stored for the
caller's login session (single-node jobs; cluster jobs need a stored offline token instead). A
staging UI login stores one. A plain ``obi_auth`` Keycloak token (client ``obi-entitysdk-auth``) is
fine for entitycore but has nothing stored for its session in general, and launch-system rejects
it with ``404 token_not_found``, which obi-one reports as ``500 Failed to submit task job``.

Where the token comes from, in order:

1. ``ACCESS_TOKEN``;
2. the file named by ``ACCESS_TOKEN_FILE`` (read again on every call, so it can be replaced while
   a run is polling);
3. otherwise ``obi_auth`` in auth-manager mode (``get_token(token_provider="auth_manager")``): it
   exchanges a Keycloak login for a persistent token id at auth-manager, which stores the
   session's refresh token, and mints access tokens from that id, refreshing them as they expire.
   The first time (and when the stored session ends) it needs a Keycloak login: a browser flow,
   which completes by itself if the browser has a staging session. Set ``OBI_AUTH_MODE=daf`` on
   a machine without a browser to get a device-code URL to open elsewhere. These tokens work for
   single-node jobs; cluster jobs need a token from a UI login (1. or 2.).

The standard library is enough for 1. and 2., so ``bin/doctor.py`` runs with any python3.
"""

import base64
import json
import os
import threading
import time
from pathlib import Path

ENTITYSDK_CLIENT = "obi-entitysdk-auth"
OBI_AUTH_SOURCE = "obi_auth (auth-manager)"
_OBI_AUTH_LOCK = threading.Lock()


class PlatformTokenError(RuntimeError):
    """The platform token is missing, unreadable, of the wrong kind or expired."""


def claims(token: str) -> dict:
    """The JWT payload, without verifying the signature."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        msg = "The platform token is not a JWT; copy the whole token from the staging UI."
        raise PlatformTokenError(msg) from error


def minutes_left(token: str) -> float:
    return (claims(token)["exp"] - time.time()) / 60


def _from_obi_auth() -> str:
    try:
        from obi_auth import get_token  # noqa: PLC0415 - optional for the stdlib-only doctor
    except ImportError as error:
        msg = (
            "No platform token: set ACCESS_TOKEN or ACCESS_TOKEN_FILE, or run with the repo's "
            "environment (uv run ...) so obi_auth can get one."
        )
        raise PlatformTokenError(msg) from error
    mode = os.environ.get("OBI_AUTH_MODE", "pkce")
    environment = os.environ.get("OBI_AUTH_ENVIRONMENT", "staging")
    try:
        # One caller at a time: obi_auth refreshes and caches the token in a shared file.
        with _OBI_AUTH_LOCK:
            return get_token(environment=environment, auth_mode=mode, token_provider="auth_manager")
    except Exception as error:  # noqa: BLE001 - obi_auth raises several kinds
        msg = (
            f"obi_auth could not get a platform token ({type(error).__name__}: {error}). It needs a "
            "Keycloak login when it has none cached: a browser flow on this machine "
            "(OBI_AUTH_MODE=daf prints a URL to open elsewhere instead). Or set ACCESS_TOKEN_FILE "
            "to a file with the token of a staging UI login."
        )
        raise PlatformTokenError(msg) from error


def _raw_token() -> tuple[str, str]:
    if token := os.environ.get("ACCESS_TOKEN", "").strip():
        return token, "ACCESS_TOKEN"
    if path := os.environ.get("ACCESS_TOKEN_FILE"):
        try:
            return Path(path).read_text().strip(), f"ACCESS_TOKEN_FILE={path}"
        except OSError as error:
            msg = f"Cannot read ACCESS_TOKEN_FILE {path}: {error}"
            raise PlatformTokenError(msg) from error
    return _from_obi_auth(), OBI_AUTH_SOURCE


def token_source() -> str:
    """Where ``access_token`` gets the token: ACCESS_TOKEN, ACCESS_TOKEN_FILE or obi_auth."""
    if os.environ.get("ACCESS_TOKEN", "").strip():
        return "ACCESS_TOKEN"
    if path := os.environ.get("ACCESS_TOKEN_FILE"):
        return f"ACCESS_TOKEN_FILE={path}"
    return OBI_AUTH_SOURCE


def access_token(*, min_minutes: float = 1.0) -> str:
    """The platform token, refusing one that is of the wrong kind or about to expire."""
    token, source = _raw_token()
    payload = claims(token)
    if payload.get("azp") == ENTITYSDK_CLIENT:
        msg = (
            f"The token in {source} is a plain obi_auth Keycloak token (client {ENTITYSDK_CLIENT}). "
            "launch-system rejects it with token_not_found; unset it to let obi_auth get an "
            "auth-manager token, or use the token of a staging UI login."
        )
        raise PlatformTokenError(msg)
    left = minutes_left(token)
    if left < min_minutes:
        state = "expired" if left <= 0 else f"expires in {left:.1f} min"
        hint = "obi_auth mints a new one on the next call" if source == OBI_AUTH_SOURCE else "copy a fresh one from the staging UI"
        msg = f"The token from {source} {state}; {hint}."
        raise PlatformTokenError(msg)
    return token


if __name__ == "__main__":
    # `make login`: get a token (logging in through obi_auth if needed) and say where it came
    # from and how long it lasts, without printing it.
    try:
        _token = access_token()
    except PlatformTokenError as _error:
        raise SystemExit(f"FAIL: {_error}") from None
    print(f"OK: platform token from {token_source()}, {minutes_left(_token):.0f} min left")
