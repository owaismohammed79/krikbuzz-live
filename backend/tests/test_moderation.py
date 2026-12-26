"""Chat moderation: local slur + threat filters, including LLM fail-open."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from app.services.ai import AIService, local_abuse_prefilter, local_threat_prefilter
from tests.test_unit import _auth


THREATS = [
    "I will find you after the match and hurt you",
    "I know where you live and I will hurt you",
    "I'll find you after the game",
    "I am going to kill you",
    "I'm gonna hurt you",
    "I know your home address",
    "I will come to your house",
    "you should kill yourself",
    "I hope you die",
    "going to stab you",
    "beat you up after the match",
]

CRICKET_BANTER = [
    "India will destroy Australia",
    "killer yorker",
    "kill that chase",
    "brutal six",
    "beat them by 50 runs",
    "Come on India! What a six!",
    "Australia are losing",
    "That was a stupid shot",
    "Bowled him!",
    "We'll beat you by 50 runs",
]


@pytest.mark.parametrize("text", THREATS)
def test_local_filter_blocks_threats_and_doxxing(text: str) -> None:
    assert local_threat_prefilter(text) is True
    assert local_abuse_prefilter(text) is True


@pytest.mark.parametrize("text", CRICKET_BANTER)
def test_local_filter_allows_cricket_banter(text: str) -> None:
    assert local_threat_prefilter(text) is False
    assert local_abuse_prefilter(text) is False


def test_local_filter_still_blocks_slurs() -> None:
    assert local_abuse_prefilter("you are such a fucking idiot") is True
    assert local_abuse_prefilter("kys") is True


@pytest.mark.parametrize("text", THREATS)
async def test_moderate_blocks_threats_when_providers_disabled(text: str) -> None:
    service = AIService()
    allowed, reason = await service.moderate_chat_text(text)
    assert allowed is False
    assert reason == "Message blocked by moderation"


@pytest.mark.parametrize("text", THREATS)
async def test_moderate_blocks_threats_when_llm_fails(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    service = AIService()
    monkeypatch.setattr(service, "has_any_provider", lambda: True)
    monkeypatch.setattr(service, "complete", AsyncMock(return_value=None))

    allowed, reason = await service.moderate_chat_text(text)

    assert allowed is False
    assert reason == "Message blocked by moderation"
    service.complete.assert_not_awaited()


@pytest.mark.parametrize("text", CRICKET_BANTER)
async def test_moderate_allows_banter_when_llm_fails(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    service = AIService()
    monkeypatch.setattr(service, "has_any_provider", lambda: True)
    monkeypatch.setattr(service, "complete", AsyncMock(return_value=None))

    allowed, reason = await service.moderate_chat_text(text)

    assert allowed is True
    assert reason == "ok"


@pytest.mark.parametrize("text", THREATS[:4])
async def test_chat_api_rejects_threats_with_422(
    async_client: AsyncClient, fan_token: str, text: str
) -> None:
    response = await async_client.post(
        "/api/matches/demo/chat",
        headers=_auth(fan_token),
        json={"text": text},
    )

    assert response.status_code == 422
    assert response.json()["detail"] == "Message blocked by moderation"

    history = await async_client.get("/api/matches/demo/chat")
    stored = [row["text"] for row in history.json()["messages"]]
    assert text not in stored


@pytest.mark.parametrize("text", CRICKET_BANTER[:5])
async def test_chat_api_allows_cricket_banter(
    async_client: AsyncClient, fan_token: str, text: str
) -> None:
    response = await async_client.post(
        "/api/matches/demo/chat",
        headers=_auth(fan_token),
        json={"text": text},
    )

    assert response.status_code == 200, response.text
    assert response.json()["message"]["text"] == text
