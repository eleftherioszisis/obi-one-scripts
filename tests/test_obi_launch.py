import httpx
import pytest

from scripts import obi_launch
from scripts.platform_token import PlatformTokenError

REAL_CLIENT = httpx.Client  # tests replace obi_launch's httpx.Client with clients built from this


def client(responses):
    """An httpx client whose requests get *responses* in order (or one response for all)."""
    sequence = iter(responses) if isinstance(responses, list) else None

    def handler(request):
        response = next(sequence) if sequence else responses
        if isinstance(response, Exception):
            raise response
        return response

    return REAL_CLIENT(transport=httpx.MockTransport(handler), base_url="http://service")


def ok(status):
    return httpx.Response(200, json={"status": status})


class TestServiceUrl:
    def test_env_wins(self, monkeypatch):
        monkeypatch.setenv("OBI_ONE_URL", "http://example:9000/")
        assert obi_launch.service_url() == "http://example:9000"

    @pytest.mark.parametrize(
        ("answering", "expected"),
        [
            ({"http://127.0.0.1:8101", "http://127.0.0.1:8100"}, "http://127.0.0.1:8101"),
            ({"http://127.0.0.1:8100"}, "http://127.0.0.1:8100"),
            (set(), "http://127.0.0.1:8101"),
        ],
    )
    def test_branch_service_first(self, monkeypatch, answering, expected):
        def get(url, **_kwargs):
            base = url.removesuffix("/docs")
            if base in answering:
                return httpx.Response(200)
            raise httpx.ConnectError("refused")

        monkeypatch.setattr(obi_launch.httpx, "get", get)
        assert obi_launch.service_url() == expected

    def test_describe(self):
        obi_launch.STATE_DIR.mkdir(parents=True)
        (obi_launch.STATE_DIR / "service-8101.ref").write_text(
            "launch_commit=4f081fdab1dd1fc9c72fc5b04fd405ec6066a1b4\ncode_dir=/x/obi-one\n"
        )
        assert "jobs run commit:4f081fdab1dd" in obi_launch.describe_service("http://127.0.0.1:8101")
        assert "last release tag" in obi_launch.describe_service("http://127.0.0.1:8100")
        assert "its release" in obi_launch.describe_service(
            "https://staging.cell-a.openbraininstitute.org/api/obi-one"
        )


class TestWaitForJob:
    def test_retries_failed_requests(self):
        responses = [httpx.Response(502), httpx.ReadTimeout("t"), httpx.Response(200, json={}), ok("running"), ok("done")]
        with client(responses) as http:
            assert obi_launch.wait_for_job(http, "j", headers=lambda: {})["status"] == "done"

    def test_gives_up_after_consecutive_failures(self, monkeypatch):
        monkeypatch.setattr(obi_launch, "MAX_POLL_FAILURES", 3)
        with client(httpx.Response(502)) as http, pytest.raises(RuntimeError, match="Gave up"):
            obi_launch.wait_for_job(http, "j", headers=lambda: {})

    def test_waits_for_a_token_without_counting_failures(self, monkeypatch):
        monkeypatch.setattr(obi_launch, "MAX_POLL_FAILURES", 2)
        calls = {"n": 0}

        def headers():
            calls["n"] += 1
            if calls["n"] <= 10:
                raise PlatformTokenError("expired")
            return {}

        with client([ok("running"), ok("done")]) as http:
            assert obi_launch.wait_for_job(http, "j", headers=headers)["status"] == "done"
        assert calls["n"] > 10

    def test_overall_limit(self, monkeypatch):
        monkeypatch.setattr(obi_launch, "MAX_JOB_WAIT", -1)
        with client(ok("running")) as http, pytest.raises(TimeoutError):
            obi_launch.wait_for_job(http, "j", headers=lambda: {})


class TestFollow:
    def test_keeps_the_job_id_when_giving_up(self, monkeypatch, tmp_path):
        monkeypatch.setattr(obi_launch, "MAX_POLL_FAILURES", 2)
        monkeypatch.setattr(obi_launch.httpx, "Client", lambda **kw: client(httpx.Response(502)))
        with pytest.raises(obi_launch.JobFollowError) as error:
            obi_launch.follow("job-1", tmp_path / "job.log", activity_id="act-1", base_url="http://s")
        assert (error.value.job_id, error.value.activity_id) == ("job-1", "act-1")
        assert "Gave up following job job-1" in str(error.value)

    def test_writes_redacted_logs_and_raises_unless_done(self, monkeypatch, tmp_path):
        job = {"status": "error", "logs": {"stream": [{"message_type": "stderr", "stderr": "GET x?Signature=secret123"}]}}
        monkeypatch.setattr(obi_launch.httpx, "Client", lambda **kw: client(httpx.Response(200, json=job)))
        with pytest.raises(RuntimeError, match="ended with status 'error'"):
            obi_launch.follow("job-2", tmp_path / "job.log", base_url="http://s")
        log = (tmp_path / "job.log").read_text()
        assert "Signature=<redacted>" in log and "secret123" not in log


class TestServiceLogHint:
    def test_only_this_launch(self):
        obi_launch.STATE_DIR.mkdir(parents=True)
        log = obi_launch.STATE_DIR / "service-8101.log"
        log.write_text("RuntimeError: Job submission failed!\nOLD reply\n")
        since = log.stat().st_size
        with log.open("a") as handle:
            handle.write("noise\nRuntimeError: Job submission failed!\nNEW reply\n")
        assert "NEW reply" in obi_launch.service_log_hint("http://127.0.0.1:8101", since=since)
        assert "for this launch" in obi_launch.service_log_hint("http://127.0.0.1:8101", since=log.stat().st_size)

    def test_no_log(self):
        assert "make run-local" in obi_launch.service_log_hint("http://127.0.0.1:8100")


def test_endpoint_for():
    class NestCircuitSimulationScanConfig: ...

    class Brian2CircuitSimulationScanConfig: ...

    assert obi_launch.endpoint_for(NestCircuitSimulationScanConfig) == "/generated/nest-circuit-simulation-scan-config-generate-grid"
    assert obi_launch.endpoint_for(Brian2CircuitSimulationScanConfig) == "/generated/brian-2-circuit-simulation-scan-config-generate-grid"
