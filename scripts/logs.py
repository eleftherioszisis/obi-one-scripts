"""Logging for the scripts, without secrets in the output.

entitysdk downloads assets through presigned S3 URLs, and its HTTP clients (``httpx2``, as well as
``httpx`` and ``httpcore``) log every request URL at INFO and headers at DEBUG. Those URLs carry a
temporary ``X-Amz-Security-Token``. ``setup_logging`` keeps the HTTP clients at WARNING, and every
line goes through ``redact``, which also covers job logs and anything else that echoes such a URL.
"""

import logging
import re

HTTP_LOGGERS = ("httpx", "httpx2", "httpcore", "httpcore2", "urllib3")

_SECRETS = [
    # presigned URL query parameters (S3 SigV2/V4)
    (re.compile(r"(?i)((?:x-amz-security-token|x-amz-signature|x-amz-credential|signature|awsaccesskeyid)=)[^&\s'\"<>]+"), r"\1<redacted>"),
    # bearer tokens in headers or messages
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]{20,}"), r"\1<redacted>"),
]


def redact(text: str) -> str:
    """*text* with presigned-URL credentials and bearer tokens replaced by ``<redacted>``."""
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        cleaned = redact(message)
        if cleaned != message:
            record.msg, record.args = cleaned, None
        return True


def setup_logging(level: int = logging.INFO, fmt: str = "%(asctime)s %(name)s %(levelname)s %(message)s") -> None:
    """Configure the root logger for a script: *level*, HTTP clients at WARNING, secrets redacted."""
    logging.basicConfig(level=level, format=fmt, force=True)
    for name in HTTP_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)
    for handler in logging.getLogger().handlers:
        handler.addFilter(RedactingFilter())
