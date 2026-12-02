import sys
import types

import pytest

from scripts import platform_token as pt


@pytest.fixture
def fake_obi_auth(monkeypatch, token):
    """obi_auth.get_token returning an auth-manager token, recording its calls."""
    calls = []

    def get_token(**kwargs):
        calls.append(kwargs)
        return token(tag="obi_auth")

    monkeypatch.setitem(sys.modules, "obi_auth", types.SimpleNamespace(get_token=get_token))
    return calls


class TestSources:
    def test_access_token_first(self, monkeypatch, token, tmp_path):
        (tmp_path / "t").write_text(token(tag="file"))
        monkeypatch.setenv("ACCESS_TOKEN_FILE", str(tmp_path / "t"))
        monkeypatch.setenv("ACCESS_TOKEN", token(tag="env"))
        assert pt.claims(pt.access_token())["tag"] == "env"
        assert pt.token_source() == "ACCESS_TOKEN"

    def test_file_when_no_env(self, monkeypatch, token, tmp_path):
        monkeypatch.delenv("ACCESS_TOKEN")
        (tmp_path / "t").write_text(token(tag="file") + "\n")
        monkeypatch.setenv("ACCESS_TOKEN_FILE", str(tmp_path / "t"))
        assert pt.claims(pt.access_token())["tag"] == "file"

    def test_file_is_read_again_on_every_call(self, monkeypatch, token, tmp_path):
        monkeypatch.delenv("ACCESS_TOKEN")
        path = tmp_path / "t"
        monkeypatch.setenv("ACCESS_TOKEN_FILE", str(path))
        path.write_text(token(tag="first"))
        assert pt.claims(pt.access_token())["tag"] == "first"
        path.write_text(token(tag="second"))
        assert pt.claims(pt.access_token())["tag"] == "second"

    def test_obi_auth_auth_manager_by_default(self, monkeypatch, fake_obi_auth):
        monkeypatch.delenv("ACCESS_TOKEN")
        assert pt.claims(pt.access_token())["tag"] == "obi_auth"
        assert fake_obi_auth[-1]["token_provider"] == "auth_manager"
        assert pt.token_source() == pt.OBI_AUTH_SOURCE

    def test_obi_auth_mode_from_env(self, monkeypatch, fake_obi_auth):
        monkeypatch.delenv("ACCESS_TOKEN")
        monkeypatch.setenv("OBI_AUTH_MODE", "daf")
        pt.access_token()
        assert fake_obi_auth[-1]["auth_mode"] == "daf"

    def test_obi_auth_failure_is_a_token_error(self, monkeypatch):
        def failing(**_kwargs):
            raise RuntimeError("Local server failed to authenticate.")

        monkeypatch.setitem(sys.modules, "obi_auth", types.SimpleNamespace(get_token=failing))
        monkeypatch.delenv("ACCESS_TOKEN")
        with pytest.raises(pt.PlatformTokenError, match="OBI_AUTH_MODE=daf"):
            pt.access_token()


class TestRefusals:
    def test_plain_keycloak_token(self, monkeypatch, token):
        monkeypatch.setenv("ACCESS_TOKEN", token(azp=pt.ENTITYSDK_CLIENT))
        with pytest.raises(pt.PlatformTokenError, match="token_not_found"):
            pt.access_token()

    def test_expired(self, monkeypatch, token):
        monkeypatch.setenv("ACCESS_TOKEN", token(minutes=-1))
        with pytest.raises(pt.PlatformTokenError, match="expired"):
            pt.access_token()

    def test_not_a_jwt(self, monkeypatch):
        monkeypatch.setenv("ACCESS_TOKEN", "abc")
        with pytest.raises(pt.PlatformTokenError, match="not a JWT"):
            pt.access_token()

    def test_missing_file(self, monkeypatch, tmp_path):
        monkeypatch.delenv("ACCESS_TOKEN")
        monkeypatch.setenv("ACCESS_TOKEN_FILE", str(tmp_path / "missing"))
        with pytest.raises(pt.PlatformTokenError, match="Cannot read"):
            pt.access_token()
