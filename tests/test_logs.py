import io
import logging

import pytest

from scripts.logs import redact, setup_logging

PRESIGNED = (
    "https://bucket.s3.amazonaws.com/a/b.h5?AWSAccessKeyId=ASIAXYZ&Signature=abc%2Fdef"
    "&x-amz-security-token=IQoJb3JpZ2luX2VjEJr%2F&Expires=1"
)
SECRETS = ("ASIAXYZ", "abc%2Fdef", "IQoJb3JpZ2luX2VjEJr")


class TestRedact:
    def test_presigned_url(self):
        text = redact(f"GET {PRESIGNED}")
        assert not any(secret in text for secret in SECRETS)
        assert "Expires=1" in text  # the rest of the URL is kept

    def test_sigv4_parameters(self):
        text = redact("?X-Amz-Credential=AKIA%2F&X-Amz-Signature=deadbeef&X-Amz-Date=1")
        assert "AKIA" not in text and "deadbeef" not in text and "X-Amz-Date=1" in text

    def test_bearer_token(self):
        assert "eyJhbGci" not in redact("Authorization: Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.x")

    def test_plain_text_untouched(self):
        assert redact("Job 123 status: done") == "Job 123 status: done"


class TestSetupLogging:
    @pytest.fixture
    def stream(self):
        setup_logging()
        buffer = io.StringIO()
        handler = logging.getLogger().handlers[0]
        handler.setStream(buffer)
        yield buffer
        logging.getLogger().handlers.clear()

    def test_http_client_request_lines_dropped(self, stream):
        logging.getLogger("httpx2").info("HTTP Request: GET %s", PRESIGNED)
        logging.getLogger("httpx").info("HTTP Request: GET %s", PRESIGNED)
        assert stream.getvalue() == ""

    def test_other_loggers_redacted(self, stream):
        logging.getLogger("entitysdk").info("download %s", PRESIGNED)
        output = stream.getvalue()
        assert "download" in output
        assert not any(secret in output for secret in SECRETS)
