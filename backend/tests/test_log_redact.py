"""Secret redaction for console and process logs."""

from __future__ import annotations

import logging

import pytest

from app.services.ai import AIService
from app.services.log_redact import REDACTED, install_log_redaction, redact_text


def test_redact_text_masks_query_keys_bearer_tokens_and_provider_shapes() -> None:
    gemini = "AIzaSyDummyKeyValue1234567890"
    groq = "gsk_abcdefghijklmnopqrstuvwxyz123456"
    openrouter = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"
    raw = (
        f"HTTP Request: POST https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini:generateContent?key={gemini} "
        f"Authorization: Bearer {groq} "
        f"x-goog-api-key: {gemini} "
        f"openrouter={openrouter}"
    )
    cleaned = redact_text(raw)
    assert gemini not in cleaned
    assert groq not in cleaned
    assert openrouter not in cleaned
    assert REDACTED in cleaned
    assert "generateContent" in cleaned


def test_redact_text_masks_configured_env_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret-gemini-key")
    cleaned = redact_text("using super-secret-gemini-key for commentary")
    assert "super-secret-gemini-key" not in cleaned
    assert REDACTED in cleaned


def test_log_record_factory_redacts_httpx_style_urls(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    install_log_redaction()
    secret = "AIzaSyDummyKeyValue1234567890"
    monkeypatch.setenv("GEMINI_API_KEY", secret)
    logger = logging.getLogger("httpx")
    with caplog.at_level(logging.INFO, logger="httpx"):
        logger.info(
            'HTTP Request: POST https://generativelanguage.googleapis.com/v1beta/models/gemini:generateContent?key=%s "HTTP/1.1 200 OK"',
            secret,
        )
    joined = " ".join(record.getMessage() for record in caplog.records)
    assert secret not in joined
    assert REDACTED in joined


@pytest.mark.asyncio
async def test_gemini_sends_api_key_in_header_not_query(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AIService()
    captured: dict[str, object] = {}

    async def fake_post(url: str, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs.get("headers")
        captured["params"] = kwargs.get("params")
        return {"candidates": [{"content": {"parts": [{"text": "A single off the bat."}]}}]}

    monkeypatch.setattr(service, "_gemini_key", lambda: "AIzaSyDummyKeyValue1234567890")
    monkeypatch.setattr(service, "_post_json", fake_post)

    text = await service._call_gemini_model(
        "gemini-helium",
        system="s",
        user="u",
        timeout=1.0,
        temperature=0.0,
        max_tokens=8,
    )

    assert text == "A single off the bat."
    assert "key=" not in str(captured["url"])
    assert captured["params"] in (None, {})
    headers = captured["headers"]
    assert isinstance(headers, dict)
    assert headers["x-goog-api-key"] == "AIzaSyDummyKeyValue1234567890"
