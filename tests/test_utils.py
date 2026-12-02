from types import SimpleNamespace

from scripts import obi_launch, utils
from scripts.platform_token import claims


def manager(tmp_path):
    return utils.RemoteTaskManager(
        output_dir=tmp_path / "out",
        task_type="circuit_simulation",
        subdomain="cell_a",
        obi_one_deployment="local",
        launch_system_deployment="staging",
        db_deployment="staging",
    )


def test_local_deployment_uses_the_shared_service(monkeypatch):
    monkeypatch.setenv("OBI_ONE_URL", "http://127.0.0.1:8101")
    assert utils.obi_one_url("local") == obi_launch.service_url() == "http://127.0.0.1:8101"


def test_default_domain_is_the_staging_test_project(tmp_path):
    assert manager(tmp_path)._virtual_lab_id == utils.LAB_ID_STAGING_TEST


def test_token_is_read_on_every_request(monkeypatch, tmp_path, token):
    path = tmp_path / "token"
    monkeypatch.delenv("ACCESS_TOKEN")
    monkeypatch.setenv("ACCESS_TOKEN_FILE", str(path))
    path.write_text(token(tag="first"))
    m = manager(tmp_path)
    first = m._headers()["Authorization"].split()[1]
    path.write_text(token(tag="second"))
    second = m._headers()["Authorization"].split()[1]
    assert (claims(first)["tag"], claims(second)["tag"]) == ("first", "second")


def test_previous_outputs_are_kept(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "old.txt").write_text("x")
    utils.clean_dir_if_exists(out)
    assert (tmp_path / "out.previous" / "old.txt").exists()
    assert not any(out.iterdir())


def test_print_messages_is_markup_and_emoji_safe(capsys):
    utils.print_messages([
        {"message_type": "stderr", "stderr": "WARNING:x:[stderr] [/bold] [red]"},
        {"message_type": "log", "level": "INFO", "message": "[PHASE] GET y?Signature=abc123"},
    ])
    out = capsys.readouterr().out
    assert "WARNING:x:[stderr] [/bold] [red]" in out
    assert "Signature=<redacted>" in out and "abc123" not in out


def test_poll_status_returns_when_finished(monkeypatch):
    states = iter(["pending", "running", "done"])
    db = utils.DBClient.__new__(utils.DBClient)
    monkeypatch.setattr(utils.DBClient, "get_entity", lambda self, **_kw: SimpleNamespace(status=next(states)))
    monkeypatch.setattr(utils, "sleep", lambda _s: None)
    assert db.poll_status(activity_id="a", activity_type=None).status == "done"
