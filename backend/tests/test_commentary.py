"""Grounded fallback commentary and provider 404 handling."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from app.services import ai as ai_module
from app.services.ai import (
    AIService,
    OPENROUTER_MODELS,
    ProviderUnavailable,
    factual_commentary_fallback,
)

INVENTED = (
    "cover drive",
    "midwicket",
    "fine leg",
    "crowd",
    "pull shot",
    "sweep",
    "wagon",
)


def _ball(**overrides):
    payload = {
        "seq": 7,
        "over_num": 2,
        "ball_in_over": 3,
        "striker": "Rohit Sharma",
        "non_striker": "Shubman Gill",
        "bowler": "Pat Cummins",
        "runs_off_bat": 0,
        "extras": 0,
        "extra_type": "none",
        "is_wicket": False,
        "wicket_type": None,
        "dismissed_batter": None,
    }
    payload.update(overrides)
    return payload


def _assert_grounded(line: str, ball: dict) -> None:
    assert line
    assert line.endswith(".")
    assert "\n" not in line
    lowered = line.lower()
    for term in INVENTED:
        assert term not in lowered
    if ball.get("striker"):
        assert ball["striker"] in line or ball.get("dismissed_batter") in line
    if ball.get("bowler"):
        assert ball["bowler"] in line


def test_openrouter_defaults_are_current_free_ids() -> None:
    assert "meta-llama/llama-3.3-70b-instruct:free" not in OPENROUTER_MODELS
    assert "google/gemma-3-27b-it:free" not in OPENROUTER_MODELS
    assert "openrouter/free" in OPENROUTER_MODELS
    assert any(model.endswith(":free") or model == "openrouter/free" for model in OPENROUTER_MODELS)


def test_fallback_dot_ball_is_natural_and_grounded() -> None:
    ball = _ball(runs_off_bat=0)
    line = factual_commentary_fallback(ball)
    _assert_grounded(line, ball)
    assert line not in {"No run.", "No run off the bat."}
    assert "no run" in line.lower()


@pytest.mark.parametrize("runs", [1, 2, 3, 4, 6])
def test_fallback_scoring_balls_mention_runs_without_inventing_shots(runs: int) -> None:
    ball = _ball(runs_off_bat=runs, seq=10 + runs)
    line = factual_commentary_fallback(ball)
    _assert_grounded(line, ball)
    assert line not in {f"{runs} run off the bat.", f"{runs} runs off the bat.", "1 run off the bat."}
    if runs == 4:
        assert "four" in line.lower()
    elif runs == 6:
        assert "six" in line.lower()
    else:
        assert (
            str(runs) in line
            or (runs == 1 and ("single" in line.lower() or "one run" in line.lower()))
        )


@pytest.mark.parametrize(
    ("extra_type", "extras", "needle"),
    [
        ("wide", 1, "wide"),
        ("noball", 1, "no-ball"),
        ("bye", 1, "bye"),
        ("legbye", 2, "leg-bye"),
    ],
)
def test_fallback_extras_are_named(extra_type: str, extras: int, needle: str) -> None:
    ball = _ball(extra_type=extra_type, extras=extras, runs_off_bat=0, seq=20)
    line = factual_commentary_fallback(ball)
    _assert_grounded(line, ball)
    assert needle in line.lower()
    assert line not in {"1 bye.", "1 run off the bat."}


def test_fallback_wicket_names_batter_and_dismissal() -> None:
    ball = _ball(
        is_wicket=True,
        wicket_type="bowled",
        dismissed_batter="Rohit Sharma",
        seq=21,
    )
    line = factual_commentary_fallback(ball)
    _assert_grounded(line, ball)
    assert "Rohit Sharma" in line
    assert "bowled" in line.lower()
    assert "out" in line.lower()


def test_fallback_is_varied_across_deliveries() -> None:
    lines = {
        factual_commentary_fallback(_ball(seq=seq, ball_in_over=(seq % 6) + 1, runs_off_bat=0))
        for seq in range(1, 13)
    }
    assert len(lines) >= 2


async def test_commentary_uses_fallback_when_providers_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AIService()
    monkeypatch.setattr(service, "has_any_provider", lambda: True)
    monkeypatch.setattr(service, "complete", AsyncMock(return_value=None))
    ball = _ball(runs_off_bat=4, seq=4)

    line = await service._generate_commentary_line(ball)

    assert line == factual_commentary_fallback(ball)
    service.complete.assert_awaited_once()


async def test_commentary_uses_fallback_when_no_providers() -> None:
    service = AIService()
    ball = _ball(runs_off_bat=1, seq=5)
    line = await service._generate_commentary_line(ball)
    assert line == factual_commentary_fallback(ball)


async def test_404_model_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    service = AIService()
    calls: list[str] = []

    async def fake_compat(**kwargs):
        calls.append(kwargs["model"])
        raise ProviderUnavailable("http 404")

    monkeypatch.setattr(service, "_openrouter_key", lambda: "test-key")
    monkeypatch.setattr(service, "_call_openai_compat", fake_compat)

    first = await service._call_provider(
        "openrouter",
        purpose="commentary",
        system="s",
        user="u",
        timeout=1.0,
        temperature=0.0,
        max_tokens=8,
    )
    second = await service._call_provider(
        "openrouter",
        purpose="commentary",
        system="s",
        user="u",
        timeout=1.0,
        temperature=0.0,
        max_tokens=8,
    )

    assert first is None
    assert second is None
    assert calls == list(OPENROUTER_MODELS)
    assert len(calls) == len(OPENROUTER_MODELS)


def test_openrouter_models_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_MODELS", "custom/free-a, custom/free-b")
    assert ai_module._models_from_env("OPENROUTER_MODELS", OPENROUTER_MODELS) == (
        "custom/free-a",
        "custom/free-b",
    )
