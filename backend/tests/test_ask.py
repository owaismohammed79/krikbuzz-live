"""A model can select an operation, never provide a statistic or player."""

from unittest.mock import AsyncMock

import pytest

from app.services.ai import AIService, UNSUPPORTED_ANSWER
from tests.test_unit import _two_innings_facts


@pytest.mark.parametrize("output", [
    "Travis Head has scored 10 runs.",
    '{"intent":"PLAYER_STATS","player":"Travis Head"}',
    '{"intent":"OVER_RUNS","over_num":1}',
    '{"intent":"GENERAL_MATCH_QUERY"}',
    None,
])
async def test_unknown_question_cannot_import_model_facts(monkeypatch, output):
    service = AIService()
    monkeypatch.setattr(service, "has_any_provider", lambda: True)
    complete = AsyncMock(return_value=output)
    monkeypatch.setattr(service, "complete", complete)
    question = "what was the crowd chanting?"
    answer = await service._answer_from_facts(_two_innings_facts(), [], question, question)
    assert answer == UNSUPPORTED_ANSWER
    complete.assert_awaited_once()
    assert complete.call_args.kwargs["purpose"] == "ask_intent"


async def test_only_unknown_wording_uses_classifier(monkeypatch):
    service = AIService()
    monkeypatch.setattr(service, "has_any_provider", lambda: True)
    complete = AsyncMock(return_value="TOP_SCORER")
    monkeypatch.setattr(service, "complete", complete)
    facts = _two_innings_facts()

    async def ask(question):
        return await service._answer_from_facts(facts, [], question, question)

    expected = await ask("who is the best batter?")
    assert "Rohit Sharma" in expected and "36 runs" in expected
    assert "No batter has scored" in await ask("who is the best batter this innings?")
    complete.assert_not_awaited()
    assert await ask("whose tally leads the pack?") == expected
    complete.assert_awaited_once()
