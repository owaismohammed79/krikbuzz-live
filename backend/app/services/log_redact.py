"""Redact secrets from console and process logs.

httpx logs every request URL at INFO. A Gemini key previously travelled in the
query string, so those lines printed the live key into the terminal. This
module rewrites log records (and, outside pytest, stdout/stderr) before they
are emitted.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import TextIO

REDACTED = "[REDACTED]"

_SECRET_ENV_NAMES = (
    "GEMINI_API_KEY",
    "GROQ_API_KEY",
    "OPENROUTER_API_KEY",
    "GOOGLE_API_KEY",
    "JWT_SECRET",
    "ADMIN_PASSWORD",
)

# Exact-value replacement must not swallow common words such as the default
# Postgres password ``postgres``, which is a substring of ``postgresql``.
_COMMON_NON_SECRETS = frozenset({"postgres", "password", "localhost", "krikbuzz"})

_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+"),
    re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._\-+=/]+"),
    re.compile(
        r"(?i)([?&](?:key|api[_-]?key|access_token|token|password|secret|auth)=)[^&\s\"']+"
    ),
    re.compile(
        r"(?i)((?:api[_-]?key|x-goog-api-key|x-api-key|client_secret)\s*[:=]\s*)\S+"
    ),
    re.compile(r"(://[^:/?#\s]+:)([^@/?#\s]+)(@)"),
    re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"),
    re.compile(r"\bgsk_[0-9A-Za-z]{20,}\b"),
    re.compile(r"\bsk-or-v1-[0-9A-Za-z\-_]+\b"),
    re.compile(r"\bsk-[0-9A-Za-z]{20,}\b"),
)

_installed = False
_original_factory = logging.getLogRecordFactory()


def _configured_secrets() -> list[str]:
    values: list[str] = []
    for name in _SECRET_ENV_NAMES:
        raw = (os.environ.get(name) or "").strip()
        if len(raw) >= 8 and raw.lower() not in _COMMON_NON_SECRETS:
            values.append(raw)
    try:
        from app.config import settings
    except Exception:
        settings = None  # type: ignore[assignment]
    if settings is not None:
        for attr in (
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "OPENROUTER_API_KEY",
            "JWT_SECRET",
            "ADMIN_PASSWORD",
        ):
            raw = str(getattr(settings, attr, "") or "").strip()
            if len(raw) >= 8 and raw.lower() not in _COMMON_NON_SECRETS:
                values.append(raw)
    unique = {value for value in values if value and value != REDACTED}
    return sorted(unique, key=len, reverse=True)


def redact_text(value: str) -> str:
    """Return ``value`` with API keys, bearer tokens, and URL passwords masked."""
    if not value:
        return value
    redacted = value
    for secret in _configured_secrets():
        if secret in redacted:
            redacted = redacted.replace(secret, REDACTED)
    for pattern in _PATTERNS:
        if pattern.groups >= 3:
            redacted = pattern.sub(rf"\1{REDACTED}\3", redacted)
        elif pattern.groups:
            redacted = pattern.sub(rf"\1{REDACTED}", redacted)
        else:
            redacted = pattern.sub(REDACTED, redacted)
    return redacted


def _redacting_factory(*args, **kwargs):  # type: ignore[no-untyped-def]
    record = _original_factory(*args, **kwargs)
    try:
        message = record.getMessage()
    except Exception:
        return record
    record.msg = redact_text(message)
    record.args = ()
    if record.exc_text:
        record.exc_text = redact_text(record.exc_text)
    return record


class _RedactingStream:
    def __init__(self, wrapped: TextIO) -> None:
        self._wrapped = wrapped

    def write(self, data: str) -> int:
        if isinstance(data, str):
            data = redact_text(data)
        return self._wrapped.write(data)

    def writelines(self, lines) -> None:  # type: ignore[no-untyped-def]
        self._wrapped.writelines(redact_text(line) if isinstance(line, str) else line for line in lines)

    def __getattr__(self, name: str):
        return getattr(self._wrapped, name)


def install_log_redaction() -> None:
    """Install process-wide secret redaction once."""
    global _installed
    if _installed:
        return
    logging.setLogRecordFactory(_redacting_factory)
    if "pytest" not in sys.modules:
        if not isinstance(sys.stdout, _RedactingStream):
            sys.stdout = _RedactingStream(sys.stdout)  # type: ignore[assignment]
        if not isinstance(sys.stderr, _RedactingStream):
            sys.stderr = _RedactingStream(sys.stderr)  # type: ignore[assignment]
    _installed = True
