"""The platform access token used for obi-one and launch-system calls.

launch-system looks up a token stored for the caller's login session. Only the token of a staging
UI login has one; an ``obi_auth`` token (client ``obi-entitysdk-auth``) is fine for entitycore but
launch-system rejects it with ``404 token_not_found``, which obi-one reports as
``500 Failed to submit task job``. So these calls never fall back to ``obi_auth``.

The token is read from ``ACCESS_TOKEN`` or, if that is unset, from the file named by
``ACCESS_TOKEN_FILE``. A file suits agents, whose shell calls do not share environment variables,
and it is re-read on every call, so a token can be replaced while a long run is polling.
"""

import base64
import json
import os
import time
from pathlib import Path

ENTITYSDK_CLIENT = "obi-entitysdk-auth"


class PlatformTokenError(RuntimeError):
    """The platform token is missing, unreadable, of the wrong kind or expired."""


def claims(token: str) -> dict:
    """The JWT payload, without verifying the signature."""
    try:
        payload = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError) as error:
        msg = "ACCESS_TOKEN is not a JWT; copy the whole token from the staging UI."
        raise PlatformTokenError(msg) from error


def minutes_left(token: str) -> float:
    return (claims(token)["exp"] - time.time()) / 60


def _raw_token() -> tuple[str, str]:
    if token := os.environ.get("ACCESS_TOKEN", "").strip():
        return token, "ACCESS_TOKEN"
    if path := os.environ.get("ACCESS_TOKEN_FILE"):
        try:
            return Path(path).read_text().strip(), f"ACCESS_TOKEN_FILE={path}"
        except OSError as error:
            msg = f"Cannot read ACCESS_TOKEN_FILE {path}: {error}"
            raise PlatformTokenError(msg) from error
    msg = (
        "No platform token: set ACCESS_TOKEN, or ACCESS_TOKEN_FILE to a file holding it "
        "(e.g. `umask 077; printf '%s' '<token>' > /tmp/obi_access_token`). Copy the token from "
        "a staging UI login; an obi_auth token is rejected by launch-system."
    )
    raise PlatformTokenError(msg)


def access_token(*, min_minutes: float = 1.0) -> str:
    """The platform token, refusing one that is of the wrong kind or about to expire."""
    token, source = _raw_token()
    payload = claims(token)
    if payload.get("azp") == ENTITYSDK_CLIENT:
        msg = (
            f"The token in {source} is an obi_auth token (client {ENTITYSDK_CLIENT}). "
            "launch-system rejects it with token_not_found; use the token of a staging UI login."
        )
        raise PlatformTokenError(msg)
    left = minutes_left(token)
    if left < min_minutes:
        state = "expired" if left <= 0 else f"expires in {left:.1f} min"
        msg = f"The token in {source} {state}; copy a fresh one from the staging UI."
        raise PlatformTokenError(msg)
    return token
