"""Shared fixtures: no test reaches a real service, token provider or job."""

import base64
import json
import time

import pytest

from scripts import obi_launch


def make_token(azp: str = "core-webapp-cell-b-azure-staging", minutes: float = 60, **claims) -> str:
    """An unsigned JWT with the claims the scripts read (azp, exp)."""

    def encode(data: dict) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    payload = {"azp": azp, "exp": time.time() + minutes * 60, "iat": time.time(), **claims}
    return f"{encode({'alg': 'none'})}.{encode(payload)}.sig"


@pytest.fixture
def token():
    return make_token


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No real token, service or state dir; polling without sleeping."""
    for name in ("ACCESS_TOKEN", "ACCESS_TOKEN_FILE", "OBI_ONE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ACCESS_TOKEN", make_token())
    monkeypatch.setattr(obi_launch, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(obi_launch, "POLL_SECONDS", 0)
    monkeypatch.setattr(obi_launch, "TOKEN_REMINDER_SECONDS", 0)
    monkeypatch.setattr(obi_launch.time, "sleep", lambda _seconds: None)
    obi_launch.service_url.cache_clear()
    obi_launch._announced.clear()
    yield
    obi_launch.service_url.cache_clear()
