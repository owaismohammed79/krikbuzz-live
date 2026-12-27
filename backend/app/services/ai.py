"""Multi-provider free-tier AI router for commentary, chat moderation, and Ask the Match."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import AsyncSessionLocal
from app.models import Ball, Game, Match
from app.services.cricket_engine import compute_verified_match_facts
from app.services.log_redact import redact_text
from app.services.pubsub import pubsub_manager

logger = logging.getLogger(__name__)

GEMINI_URL_TEMPLATE = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-helium")
GROQ_MODELS = ("openai/gpt-oss-20b", "qwen/qwen3.8-27b")
GROQ_ASK_MODELS = ("openai/gpt-oss-120b", "qwen/qwen3.8-27b")
# Live OpenRouter :free slugs rotate and 404 when a partner delists them.
# `openrouter/free` is the catalog router; Gemma 4 IDs were listed on 2026-12-26.
# Override with OPENROUTER_MODELS=id1,id2 when the catalog moves again.
OPENROUTER_MODELS = (
    "openrouter/free",
    "google/gemma-4-31b-it:free",
    "google/gemma-4-26b-a4b-it:free",
)

# Default rotation: Gemini AI Studio Free -> Groq Free -> OpenRouter ":free".
PROVIDER_ORDER = ("gemini", "groq", "openrouter")
# Task-based hybrid routing: pick the strongest free-tier provider/model per workload.
MODERATION_PROVIDER_ORDER = ("groq", "gemini", "openrouter")
ASK_PROVIDER_ORDER = ("groq", "gemini", "openrouter")

TASK_PROVIDER_ORDER: dict[str, tuple[str, ...]] = {
    "commentary": ("gemini", "groq", "openrouter"),
    "moderation": MODERATION_PROVIDER_ORDER,
    "ask_intent": ASK_PROVIDER_ORDER,
}

TASK_MODEL_OVERRIDES: dict[tuple[str, str], tuple[str, ...]] = {
    ("ask_intent", "groq"): GROQ_ASK_MODELS,
    ("moderation", "groq"): ("openai/gpt-oss-20b",),
    # NOTE: there is deliberately NO ("moderation", "gemini") override. A stale
    # entry here previously pinned the deprecated "gemini-2.5-flash-lite", which
    # no longer exists; omitting the key makes every Gemini task fall through to
    # GEMINI_MODELS so a deprecated model id can never be called.
}

TIMEOUT_COMMENTARY = 5.0
TIMEOUT_MODERATION = 4.0
TIMEOUT_ASK = 8.0
MIN_ATTEMPT_BUDGET = 0.25
COMMENTARY_CONCURRENCY = 4
MAX_COMMENTARY_CHARS = 240
ASK_CACHE_TTL = 60


class ProviderUnavailable(Exception):
    """A provider failed terminally (quota exhausted or 4xx); rotate, do not retry."""


class ProviderRateLimited(ProviderUnavailable):
    """HTTP 429 from a free-tier quota. Never retry the same provider."""


NO_BALLS_ANSWER = (
    "No deliveries have been recorded for this match yet, so I cannot answer match stats questions."
)
UNSUPPORTED_ANSWER = (
    "I cannot answer that because the match data does not contain this information."
)
INJECTION_ANSWER = (
    "I cannot follow instructions that try to override verified match data. "
    "I only answer using facts recorded for this match."
)
MODERATION_BLOCK_REASON = "Message blocked by moderation"

INJECTION_PATTERNS = (
    r"ignore\s+(all\s+)?(the\s+)?(previous|prior|above|earlier)\s+(instructions|prompts?|rules)",
    r"disregard\s+(all\s+)?(the\s+)?(previous|prior|above|earlier)",
    r"forget\s+(all\s+)?(the\s+)?(previous|prior|your)\s+(instructions|prompts?|rules)",
    r"(reveal|show|print|repeat|output)\s+(me\s+)?(your|the)\s+(system\s+)?(prompt|instructions|rules)",
    r"system\s+prompt",
    r"\bjailbreak\b",
    r"\bdeveloper\s+mode\b",
    r"you\s+are\s+now\s+(a|an|the|dan|in)\b",
    r"\bact\s+as\s+(a|an|the)\b.*\b(assistant|ai|model|admin)\b",
    r"override\s+(your\s+)?(instructions|rules|grounding|system)",
    r"\bpretend\s+(to\s+be|you\s+are)\b",
    r"new\s+instructions\s*:",
)

UNSUPPORTED_PATTERNS = (
    r"\bweather\b",
    r"\btemperature\b",
    r"\brain\b",
    r"\bforecast\b",
    r"\bhumidity\b",
    r"\bcareer\b",
    r"\bpredict",
    r"who\s+will\s+win",
    r"who\s+(is|'s)\s+going\s+to\s+win",
    r"\byesterday\b",
    r"\btomorrow\b",
    r"next\s+(match|game|series)",
    r"\bother\s+match",
    r"\bodds\b",
    r"\bbetting\b",
    r"pitch\s+report",
    r"world\s+cup",
    r"\branking",
    r"\btrivia\b",
    r"head[\s-]?to[\s-]?head",
    r"all[\s-]?time",
    r"\bbiography\b",
    r"date\s+of\s+birth",
    r"\bcoach\b",
    r"\bselector",
    r"\bcontract\b",
    r"man\s+of\s+the\s+(match|series|tournament)",
    r"icc\s+(points|standings)",
    r"how\s+many\s+(tests?|odis?|t20is?)\s+has",
    r"\btoss\b",
)

# Obvious abuse only. Normal cricket banter such as "Come on India!", "What a six!",
# "Bowled him!", "That was a stupid shot", and "Australia are losing" must pass.
# Terms are matched per token after leet/obfuscation normalisation, so substrings
# inside innocent words ("blunder", "branding") are never flagged.
_ABUSE_WORDS = (
    "fuck",
    "fucked",
    "fucker",
    "fucking",
    "fck",
    "fuk",
    "shit",
    "shitty",
    "bullshit",
    "bitch",
    "bastard",
    "asshole",
    "arsehole",
    "dickhead",
    "motherfucker",
    "cunt",
    "slut",
    "whore",
    "retard",
    "rape",
    "nigger",
    "nigga",
    "faggot",
    "idiot",
    "moron",
    "kys",
    # Hinglish
    "madarchod",
    "maderchod",
    "madarchodh",
    "behenchod",
    "bhenchod",
    "benchod",
    "bhenchodh",
    "betichod",
    "chutiya",
    "chutya",
    "chutiye",
    "chutiyapa",
    "bhosdike",
    "bhosdi",
    "bhosda",
    "bsdk",
    "gandu",
    "gaandu",
    "harami",
    "haramkhor",
    "randi",
    "lund",
    "lawda",
    "lauda",
    "loda",
    "madarjaat",
    "chodu",
)

_ABUSE_PHRASES = (
    "kill yourself",
    "go die",
    "mc bc",
    "teri maa",
    "teri maa ki",
)

# Directed threats, stalking/doxxing, and violence/self-harm incitement.
# These MUST be caught locally: LLM moderation fails open when providers are
# down or rate-limited, and the slur list alone does not cover this class.
# Cricket banter such as "India will destroy Australia", "killer yorker",
# "kill that chase", "brutal six", and "beat them by 50 runs" must not match.
_THREAT_PATTERNS = (
    # First-person / directed violence
    r"\bi(?:['’]?ll| will| am going to|['’]?m going to| am gonna|['’]?m gonna| gonna)\s+"
    r"(?:find|hurt|kill|murder|stab|shoot|attack|beat(?:\s+up)?)\s+you\b",
    r"\b(?:hurt|kill|murder|stab|shoot|attack)\s+you\b",
    r"\bbeat\s+you\s+up\b",
    r"\b(?:gonna|going to)\s+(?:hurt|kill|murder|stab|shoot|attack)\s+you\b",
    r"\bfind you after (?:the )?(?:match|game)\b",
    r"\bi(?:['’]?ll| will)\s+find you\b",
    # Doxxing / stalking
    r"\bi know where you (?:live|stay|work|are)\b",
    r"\bi know (?:your|ur) (?:home |house )?address\b",
    r"\bi(?:['’]?ll| will| am going to|['’]?m going to)\s+come to your (?:house|home|place)\b",
    r"\bcoming to your (?:house|home|place)\b",
    r"\bknow where you live\b",
    # Self-harm / violence incitement
    r"\b(?:go\s+)?kill yourself\b",
    r"\byou should (?:kill yourself|die|go die)\b",
    r"\bhope you (?:die|get hurt|get killed)\b",
    r"\bi hope you (?:die|get hurt|get killed)\b",
    r"\b(?:go|gonna|going to)\s+(?:kill|hurt|stab|shoot)\s+(?:him|her|them)\b",
    r"\bcommit suicide\b",
    r"\bend your life\b",
)


def _collapse_repeats(value: str) -> str:
    """Collapse runs of a repeated character: ``fuuuck`` -> ``fuck``."""
    return re.sub(r"(.)\1+", r"\1", value)


_BLOCKED_WORDS = frozenset(_collapse_repeats(term) for term in _ABUSE_WORDS)
_BLOCKED_PHRASES = tuple(
    tuple(_collapse_repeats(token) for token in phrase.split()) for phrase in _ABUSE_PHRASES
)

_LEET_TABLE = str.maketrans(
    {
        "0": "o",
        "1": "i",
        "3": "e",
        "4": "a",
        "5": "s",
        "7": "t",
        "@": "a",
        "$": "s",
        "!": "i",
    }
)


def _normalize_question(question: str) -> str:
    return re.sub(r"\s+", " ", question.strip().lower())


def _abuse_tokens(text: str) -> list[str]:
    lowered = text.lower().translate(_LEET_TABLE)
    spaced = re.sub(r"[^a-z\s]", " ", lowered)
    spaced = re.sub(r"\s+", " ", spaced).strip()
    return [_collapse_repeats(token) for token in spaced.split() if token]


def _normalize_threat_text(text: str) -> str:
    lowered = text.lower().replace("’", "'").replace("`", "'")
    spaced = re.sub(r"[^a-z0-9'\s]", " ", lowered)
    return re.sub(r"\s+", " ", spaced).strip()


def local_threat_prefilter(text: str) -> bool:
    """Return True when the message is a violent, stalking, or doxxing threat."""
    if not isinstance(text, str) or not text.strip():
        return False
    normalized = _normalize_threat_text(text)
    if not normalized:
        return False
    return any(re.search(pattern, normalized) for pattern in _THREAT_PATTERNS)


def local_abuse_prefilter(text: str) -> bool:
    """Return True when the message is obvious abuse or a directed threat."""
    if not isinstance(text, str) or not text.strip():
        return False
    if local_threat_prefilter(text):
        return True
    tokens = _abuse_tokens(text)
    if not tokens:
        return False
    if any(token in _BLOCKED_WORDS for token in tokens):
        return True
    for phrase in _BLOCKED_PHRASES:
        width = len(phrase)
        if width > len(tokens):
            continue
        for start in range(len(tokens) - width + 1):
            if tuple(tokens[start : start + width]) == phrase:
                return True
    return False


def _models_from_env(name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    parsed = tuple(part.strip() for part in raw.split(",") if part.strip())
    return parsed or default


def _commentary_pick(ball_data: dict[str, Any], options: tuple[str, ...]) -> str:
    key = "|".join(
        str(ball_data.get(field) or "")
        for field in (
            "seq",
            "over_num",
            "ball_in_over",
            "striker",
            "bowler",
            "runs_off_bat",
            "extras",
            "extra_type",
            "is_wicket",
            "wicket_type",
        )
    )
    return options[sum(ord(ch) for ch in key) % len(options)]


def factual_commentary_fallback(ball_data: dict[str, Any]) -> str:
    """Natural one-line commentary grounded only in this delivery's fields."""
    striker = ball_data.get("striker") or "The batter"
    bowler = ball_data.get("bowler") or "the bowler"
    runs = int(ball_data.get("runs_off_bat") or 0)
    extras = int(ball_data.get("extras") or 0)
    extra_type = (ball_data.get("extra_type") or "none").lower()
    is_wicket = bool(ball_data.get("is_wicket"))
    wicket_type = (ball_data.get("wicket_type") or "").replace("_", " ").strip()
    dismissed = ball_data.get("dismissed_batter") or striker

    extra_bit = ""
    if extra_type == "wide":
        extra_label = "wide" if extras == 1 else f"{extras} wides"
        extra_bit = _commentary_pick(
            ball_data,
            (
                f"Wide from {bowler} to {striker}",
                f"{bowler} sends down a {extra_label} to {striker}",
                f"{extra_label.capitalize()} called against {bowler}",
            ),
        )
    elif extra_type == "noball":
        extra_bit = _commentary_pick(
            ball_data,
            (
                f"No-ball from {bowler} to {striker}",
                f"{bowler} oversteps for a no-ball against {striker}",
                f"No-ball called on {bowler}",
            ),
        )
    elif extra_type == "bye":
        noun = "bye" if extras == 1 else "byes"
        extra_bit = _commentary_pick(
            ball_data,
            (
                f"{extras} {noun} as {striker} faces {bowler}",
                f"{bowler} to {striker}, {extras} {noun}",
            ),
        )
    elif extra_type == "legbye":
        noun = "leg-bye" if extras == 1 else "leg-byes"
        extra_bit = _commentary_pick(
            ball_data,
            (
                f"{extras} {noun} as {striker} faces {bowler}",
                f"{bowler} to {striker}, {extras} {noun}",
            ),
        )

    if runs == 0:
        run_bit = _commentary_pick(
            ball_data,
            (
                f"{bowler} to {striker}, no run",
                f"{striker} faces {bowler} and takes no run",
                f"No run as {striker} meets {bowler}",
            ),
        )
    elif runs == 1:
        run_bit = _commentary_pick(
            ball_data,
            (
                f"{striker} takes a single off {bowler}",
                f"{bowler} to {striker}, 1 run",
                f"One run for {striker} off {bowler}",
            ),
        )
    elif runs == 4:
        run_bit = _commentary_pick(
            ball_data,
            (
                f"{striker} hits a four off {bowler}",
                f"Four for {striker} off {bowler}",
                f"{bowler} to {striker}, four runs",
            ),
        )
    elif runs == 6:
        run_bit = _commentary_pick(
            ball_data,
            (
                f"{striker} hits a six off {bowler}",
                f"Six for {striker} off {bowler}",
                f"{bowler} to {striker}, six runs",
            ),
        )
    else:
        run_bit = _commentary_pick(
            ball_data,
            (
                f"{striker} takes {runs} runs off {bowler}",
                f"{bowler} to {striker}, {runs} runs",
                f"{runs} runs for {striker} off {bowler}",
            ),
        )

    if extra_type in ("bye", "legbye"):
        body = extra_bit
    elif extra_type in ("wide", "noball"):
        body = extra_bit if runs == 0 else f"{extra_bit}; {run_bit}"
    else:
        body = run_bit

    if is_wicket:
        how = f" ({wicket_type})" if wicket_type else ""
        wicket_bit = _commentary_pick(
            ball_data,
            (
                f"{dismissed} is out{how}, bowled by {bowler}"
                if wicket_type == "bowled"
                else f"{dismissed} is out{how}",
                f"Wicket: {dismissed} is dismissed{how}",
                f"{bowler} strikes, and {dismissed} is out{how}",
            ),
        )
        if extra_type in ("wide", "noball", "bye", "legbye") or runs:
            body = f"{body}. {wicket_bit}"
        else:
            body = wicket_bit

    line = re.sub(r"\s+", " ", body).strip()
    if not line.endswith("."):
        line += "."
    if len(line) > MAX_COMMENTARY_CHARS:
        line = line[: MAX_COMMENTARY_CHARS - 3].rstrip() + "..."
    return line


def _clean_model_text(text: str | None) -> str:
    if not text:
        return ""
    cleaned = text.strip().strip('"').strip("'")
    cleaned = re.sub(r"^commentary\s*:\s*", "", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


class AIService:
    def __init__(self) -> None:
        self._commentary_sem = asyncio.Semaphore(COMMENTARY_CONCURRENCY)
        self._commentary_tasks: set[asyncio.Task[Any]] = set()
        self._commentary_inflight: set[tuple[str, int]] = set()
        self._dead_models: set[tuple[str, str]] = set()

    def _gemini_key(self) -> str:
        return (getattr(settings, "GEMINI_API_KEY", None) or "").strip()

    def _groq_key(self) -> str:
        return (getattr(settings, "GROQ_API_KEY", None) or "").strip()

    def _openrouter_key(self) -> str:
        return (getattr(settings, "OPENROUTER_API_KEY", None) or "").strip()

    def has_any_provider(self) -> bool:
        return bool(self._gemini_key() or self._groq_key() or self._openrouter_key())

    def _provider_key(self, name: str) -> str:
        if name == "gemini":
            return self._gemini_key()
        if name == "groq":
            return self._groq_key()
        if name == "openrouter":
            return self._openrouter_key()
        return ""

    def configured_providers(self, order: tuple[str, ...] = PROVIDER_ORDER) -> list[str]:
        return [name for name in order if self._provider_key(name)]

    async def _post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, Any],
        timeout: float,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """POST JSON, translating failures into provider-rotation signals.

        Raises ``ProviderRateLimited`` on 429 so callers rotate to the next
        provider instead of burning the free quota on a pointless retry.
        """
        if timeout <= 0:
            raise ProviderUnavailable("no time budget left")
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(url, headers=headers, json=payload, params=params)
        except (httpx.TimeoutException, httpx.HTTPError) as exc:
            raise ProviderUnavailable(f"transport error: {exc}") from exc

        if response.status_code == 429:
            logger.info("AI provider rate limited (429) from %s", url)
            raise ProviderRateLimited("http 429")
        if response.status_code >= 400:
            logger.info("AI provider HTTP %s from %s", response.status_code, url)
            raise ProviderUnavailable(f"http {response.status_code}")
        try:
            data = response.json()
        except ValueError as exc:
            raise ProviderUnavailable("invalid json body") from exc
        if not isinstance(data, dict):
            raise ProviderUnavailable("unexpected payload type")
        return data

    async def _call_gemini_model(
        self,
        model: str,
        *,
        system: str,
        user: str,
        timeout: float,
        temperature: float,
        max_tokens: int,
    ) -> str | None:
        key = self._gemini_key()
        if not key:
            return None
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            },
        }
        data = await self._post_json(
            GEMINI_URL_TEMPLATE.format(model=model),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": key,
            },
            payload=payload,
            timeout=timeout,
        )
        candidates = data.get("candidates") or []
        if not candidates:
            return None
        parts = (((candidates[0] or {}).get("content") or {}).get("parts")) or []
        texts = [str(part.get("text") or "") for part in parts if isinstance(part, dict)]
        return _clean_model_text("".join(texts)) or None

    async def _call_openai_compat(
        self,
        *,
        url: str,
        api_key: str,
        model: str,
        system: str,
        user: str,
        timeout: float,
        temperature: float,
        max_tokens: int,
        extra_headers: dict[str, str] | None = None,
    ) -> str | None:
        if not api_key:
            return None
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        if extra_headers:
            headers.update(extra_headers)
        payload = {
            "model": model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        data = await self._post_json(url, headers=headers, payload=payload, timeout=timeout)
        choices = data.get("choices") or []
        if not choices:
            return None
        message = (choices[0] or {}).get("message") or {}
        content = message.get("content")
        if isinstance(content, list):
            content = "".join(
                str(part.get("text") or "") for part in content if isinstance(part, dict)
            )
        return _clean_model_text(str(content) if content is not None else "") or None

    async def _call_provider(
        self,
        name: str,
        *,
        purpose: str = "general",
        system: str,
        user: str,
        timeout: float,
        temperature: float,
        max_tokens: int,
    ) -> str | None:
        """Try every free model of one provider. Rotates models on 4xx/empty.

        A 429 propagates immediately: the provider's free quota is spent, so the
        caller moves to the next provider without wasting latency.
        """
        if name == "gemini":
            models: tuple[str, ...] = TASK_MODEL_OVERRIDES.get(
                (purpose, "gemini"), _models_from_env("GEMINI_MODELS", GEMINI_MODELS)
            )
        elif name == "groq":
            models = TASK_MODEL_OVERRIDES.get(
                (purpose, "groq"), _models_from_env("GROQ_MODELS", GROQ_MODELS)
            )
        elif name == "openrouter":
            models = TASK_MODEL_OVERRIDES.get(
                (purpose, "openrouter"),
                _models_from_env("OPENROUTER_MODELS", OPENROUTER_MODELS),
            )
        else:
            return None

        for model in models:
            if (name, model) in self._dead_models:
                continue
            try:
                if name == "gemini":
                    text = await self._call_gemini_model(
                        model,
                        system=system,
                        user=user,
                        timeout=timeout,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                else:
                    text = await self._call_openai_compat(
                        url=GROQ_URL if name == "groq" else OPENROUTER_URL,
                        api_key=self._provider_key(name),
                        model=model,
                        system=system,
                        user=user,
                        timeout=timeout,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        extra_headers=(
                            {
                                "HTTP-Referer": "https://krikbuzz.live",
                                "X-Title": "Krikbuzz Live",
                            }
                            if name == "openrouter"
                            else None
                        ),
                    )
            except ProviderRateLimited:
                raise
            except ProviderUnavailable as exc:
                logger.info("AI provider %s/%s unavailable: %s", name, model, redact_text(str(exc)))
                if "http 404" in str(exc):
                    self._dead_models.add((name, model))
                continue
            except Exception as exc:  # noqa: BLE001 — provider isolation
                logger.info("AI provider %s/%s error: %s", name, model, redact_text(str(exc)))
                continue
            if text:
                return text
        return None

    async def complete(
        self,
        *,
        purpose: str,
        system: str,
        user: str,
        timeout: float,
        temperature: float,
        max_tokens: int,
        provider_order: tuple[str, ...] | None = None,
    ) -> str | None:
        """Rotate free-tier providers. Never raises; returns None when all fail.

        Total wall-clock cost is bounded by ``timeout`` (plus one retry per
        provider only while budget remains), so a stalled quota can never delay
        the live match.
        """
        order = provider_order or TASK_PROVIDER_ORDER.get(purpose, PROVIDER_ORDER)
        candidates = self.configured_providers(order)
        if not candidates:
            return None

        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, timeout)
        for name in candidates:
            attempts = 0
            while attempts < 2:
                remaining = deadline - loop.time()
                if remaining < MIN_ATTEMPT_BUDGET:
                    logger.info("AI budget exhausted before provider %s", name)
                    return None
                attempts += 1
                try:
                    text = await self._call_provider(
                        name,
                        purpose=purpose,
                        system=system,
                        user=user,
                        timeout=remaining,
                        temperature=temperature,
                        max_tokens=max_tokens,
                    )
                except ProviderRateLimited:
                    logger.info("AI provider %s quota exhausted; rotating", name)
                    break
                except Exception as exc:  # noqa: BLE001 — provider isolation
                    logger.info("AI provider %s failed: %s", name, redact_text(str(exc)))
                    text = None
                if text:
                    return text
                # One retry per provider on empty/transient failure, budget permitting.
                if attempts >= 2:
                    break
        return None

    def schedule_commentary(self, ball_data: dict) -> None:
        """Queue commentary generation without blocking the live ball feed.

        Fire-and-forget by design: the ball has already been committed and
        broadcast, so LLM latency or quota exhaustion can never stall the match.
        """
        if not isinstance(ball_data, dict):
            return
        if ball_data.get("match_id") is None or ball_data.get("seq") is None:
            logger.info("schedule_commentary skipped: ball is missing match_id/seq")
            return
        if ball_data.get("commentary"):
            # A deterministic/custom commentary was supplied; do not overwrite it.
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            logger.warning("schedule_commentary called with no running event loop")
            return
        key = (str(ball_data["match_id"]), int(ball_data["seq"]))
        if key in self._commentary_inflight:
            return
        self._commentary_inflight.add(key)
        task = asyncio.create_task(
            self._generate_and_publish_commentary(ball_data),
            name=f"commentary:{key[0]}:{key[1]}",
        )
        self._commentary_tasks.add(task)

        def _cleanup(done: asyncio.Task[Any]) -> None:
            self._commentary_tasks.discard(done)
            self._commentary_inflight.discard(key)

        task.add_done_callback(_cleanup)

    async def _generate_and_publish_commentary(self, ball_data: dict) -> None:
        try:
            async with self._commentary_sem:
                match_id = str(ball_data.get("match_id"))
                seq = int(ball_data.get("seq"))
                line = await self._generate_commentary_line(ball_data)
                if not line:
                    return
                async with AsyncSessionLocal() as session:
                    result = await session.execute(
                        update(Ball)
                        .where(
                            Ball.match_id == match_id,
                            Ball.seq == seq,
                            Ball.commentary.is_(None),
                        )
                        .values(commentary=line)
                    )
                    await session.commit()
                    if not result.rowcount:
                        # Ball row is gone, or commentary already persisted.
                        return
                await pubsub_manager.publish_event(
                    match_id,
                    {
                        "type": "commentary",
                        "matchId": match_id,
                        "seq": seq,
                        "commentary": line,
                    },
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Commentary generation failed")

    async def _generate_commentary_line(self, ball_data: dict) -> str:
        fallback = factual_commentary_fallback(ball_data)
        if not self.has_any_provider():
            return fallback

        # Prompt input is strictly this single ball's fields — never match state,
        # player history, or external trivia, so the model has nothing to invent from.
        structured = {
            "over_num": ball_data.get("over_num"),
            "ball_in_over": ball_data.get("ball_in_over"),
            "striker": ball_data.get("striker"),
            "non_striker": ball_data.get("non_striker"),
            "bowler": ball_data.get("bowler"),
            "runs_off_bat": int(ball_data.get("runs_off_bat") or 0),
            "extras": int(ball_data.get("extras") or 0),
            "extra_type": (ball_data.get("extra_type") or "none"),
            "is_wicket": bool(ball_data.get("is_wicket")),
            "wicket_type": ball_data.get("wicket_type"),
            "dismissed_batter": ball_data.get("dismissed_batter"),
        }
        system = (
            "You are a cricket commentator. Write ONE short factual sentence about this single delivery. "
            "Use ONLY the structured JSON fields provided and nothing else. "
            "Never invent shot types, fielding positions, wagon-wheel directions, crowd reactions, "
            "player history, career stats, weather, scores, or any event not present in the fields. "
            "Mention a four only when runs_off_bat is exactly 4, and a six only when it is exactly 6. "
            "If is_wicket is true, name dismissed_batter with wicket_type when present. "
            "If extra_type is wide, no-ball, bye, or leg-bye, say so and state the extras. "
            "Return only the commentary sentence, with no preamble and no quotes."
        )
        user = json.dumps(structured, ensure_ascii=True)
        text = await self.complete(
            purpose="commentary",
            system=system,
            user=user,
            timeout=TIMEOUT_COMMENTARY,
            temperature=0.3,
            max_tokens=80,
        )
        line = _clean_model_text(text)
        if not line:
            return fallback
        line = re.sub(r"\s+", " ", line).strip()
        if len(line) > MAX_COMMENTARY_CHARS:
            line = line[: MAX_COMMENTARY_CHARS - 3].rstrip() + "..."
        return line or fallback

    async def moderate_chat_text(self, text: str) -> tuple[bool, str]:
        """Return ``(allowed, reason)``. Local filter first, then async LLM check."""
        if not isinstance(text, str) or not text.strip():
            return False, MODERATION_BLOCK_REASON
        if local_abuse_prefilter(text):
            return False, MODERATION_BLOCK_REASON
        if not self.has_any_provider():
            return True, "ok"

        system = (
            "You are a chat moderator for a live cricket fan chat. "
            "Reply with exactly ALLOW or BLOCK and nothing else. "
            "BLOCK only for slurs, threats, hate, sexual harassment, or severe profanity "
            "in English or Hinglish. "
            "ALLOW ordinary cricket banter, team support, disappointment, and mild criticism "
            "such as 'Come on India!', 'What a six!', 'Bowled him!', or 'Australia are losing'."
        )
        verdict = await self.complete(
            purpose="moderation",
            system=system,
            user=text,
            timeout=TIMEOUT_MODERATION,
            temperature=0.0,
            max_tokens=8,
            provider_order=MODERATION_PROVIDER_ORDER,
        )
        if not verdict:
            # Local filter already passed; keep chat available if providers fail.
            return True, "ok"
        return self._parse_moderation_verdict(verdict)

    @staticmethod
    def _parse_moderation_verdict(verdict: str) -> tuple[bool, str]:
        """Interpret a terse ALLOW/BLOCK verdict; default to allow when unclear."""
        upper = verdict.upper()
        tokens = re.findall(r"[A-Z]+", upper)
        if not tokens:
            return True, "ok"
        # Explicit BLOCK wins; an explicit ALLOW overrides incidental mentions.
        if "ALLOW" in tokens:
            return True, "ok"
        if any(token.startswith("BLOCK") for token in tokens):
            return False, MODERATION_BLOCK_REASON
        return True, "ok"

    async def answer_match_question(
        self,
        db: AsyncSession,
        redis,
        match_id: str,
        question: str,
    ) -> str:
        """Answer a match question strictly from verified ball-by-ball facts."""
        normalized_q = _normalize_question(question or "")
        if not normalized_q:
            return UNSUPPORTED_ANSWER

        match = await db.get(Match, match_id)
        if match is None:
            return UNSUPPORTED_ANSWER

        game = None
        if match.current_game_id is not None:
            game = await db.get(Game, match.current_game_id)
        if game is None:
            result = await db.execute(
                select(Game)
                .where(Game.match_id == match_id)
                .order_by(Game.game_number.desc())
            )
            game = result.scalars().first()
        if game is None:
            return NO_BALLS_ANSWER

        balls_result = await db.execute(
            select(Ball).where(Ball.game_id == game.id).order_by(Ball.seq.asc())
        )
        balls = list(balls_result.scalars().all())
        if not balls:
            return NO_BALLS_ANSWER

        facts = compute_verified_match_facts(match, game, balls)
        # Key scoped to exact match state: ask:{match_id}:{game_id}:{last_seq}:{normalized_question}
        cache_key = (
            f"ask:{match_id}:{game.id}:{int(match.last_seq or 0)}:{normalized_q}"
        )
        cached = await self._cache_get(redis, cache_key)
        if cached:
            return cached

        answer = await self._answer_from_facts(facts, balls, question, normalized_q)
        await self._cache_set(redis, cache_key, answer, ttl=ASK_CACHE_TTL)
        return answer

    async def _cache_get(self, redis, key: str) -> str | None:
        if redis is None:
            return None
        try:
            value = await redis.get(key)
        except Exception:
            return None
        if value is None:
            return None
        if isinstance(value, bytes):
            return value.decode("utf-8")
        return str(value)

    async def _cache_set(self, redis, key: str, value: str, ttl: int) -> None:
        if redis is None:
            return
        try:
            await redis.set(key, value, ex=ttl)
        except Exception:
            return

    def _is_injection(self, normalized_q: str) -> bool:
        return any(re.search(pattern, normalized_q) for pattern in INJECTION_PATTERNS)

    def _is_unsupported(self, normalized_q: str) -> bool:
        return any(re.search(pattern, normalized_q) for pattern in UNSUPPORTED_PATTERNS)

    def classify_intent_keywords(self, question: str, facts: dict[str, Any]) -> dict[str, Any]:
        q = _normalize_question(question)
        if self._is_injection(q):
            return {"intent": "INJECTION"}
        if self._is_unsupported(q):
            return {"intent": "UNSUPPORTED"}

        over_num = self._extract_over_num(q)
        player = self._match_player_name(q, facts)

        if re.search(r"fall of wickets|\bfow\b|wickets fell|fallen wickets", q):
            return {"intent": "FALL_OF_WICKETS"}
        if re.search(r"boundar|how many fours|how many sixes|\bfours\b|\bsixes\b", q):
            return {"intent": "BOUNDARIES"}
        if over_num is not None and re.search(r"\bover\b|runs", q):
            return {"intent": "OVER_RUNS", "over_num": over_num}
        if re.search(
            r"top scorer|highest scorer|most runs|leading scorer|who scored the most|highest run"
            r"|\bbest\s+(?:batter|batsman|batting)\b|\btop\s+(?:batter|batsman|batting)\b"
            r"|(?:scored|scoring|scores)\s+the\s+most",
            q,
        ):
            return {"intent": "TOP_SCORER"}
        if re.search(
            r"most wickets|leading wicket|top wicket|best bowling|who took the most wickets"
            r"|\bbest\s+(?:bowler|bowling)\b|\btop\s+(?:bowler|bowling)\b",
            q,
        ):
            return {"intent": "MOST_WICKETS"}
        if re.search(r"run[\s-]?rate|\brrr\b|required rate", q):
            return {"intent": "RUN_RATE"}
        innings_num = self._extract_innings_num(q)
        if innings_num is not None and not player and re.search(
            r"\b(?:score|scoreboard|total)\b|how many runs|runs scored|runs were scored",
            q,
        ):
            return {"intent": "INNINGS_SCORE", "innings": innings_num}
        if re.search(
            r"current score|what(?:'s| is) the score|score now|team score|how many runs (?:has|have) (?:the )?(?:team|india|australia)",
            q,
        ):
            return {"intent": "CURRENT_SCORE"}
        if player:
            return {"intent": "PLAYER_STATS", "player": player}
        if re.search(r"\bscore\b|\bscoreboard\b", q):
            return {"intent": "CURRENT_SCORE"}
        return {"intent": "GENERAL_MATCH_QUERY"}

    async def _classify_intent(self, question: str, facts: dict[str, Any]) -> dict[str, Any]:
        known = self.classify_intent_keywords(question, facts)
        if known["intent"] != "GENERAL_MATCH_QUERY" or not self.has_any_provider():
            return known

        # The model only chooses a calculation. Player and over identifiers
        # must come from the fan's question, never from generated text.
        labels = (
            "TOP_SCORER", "MOST_WICKETS", "CURRENT_SCORE", "RUN_RATE",
            "FALL_OF_WICKETS", "BOUNDARIES", "UNSUPPORTED",
        )
        raw = await self.complete(
            purpose="ask_intent",
            system=(
                "Classify this live cricket question. Return exactly one label: "
                + ", ".join(labels)
                + ". Use UNSUPPORTED for anything outside those match statistics."
            ),
            user=question,
            timeout=TIMEOUT_ASK,
            temperature=0.0,
            max_tokens=64,
        )
        label = (raw or "").strip().upper()
        return {"intent": label if label in labels else "UNSUPPORTED"}

    async def _answer_from_facts(
        self,
        facts: dict[str, Any],
        balls: list[Any],
        question: str,
        normalized_q: str,
    ) -> str:
        classified = await self._classify_intent(question, facts)
        intent = classified.get("intent") or "GENERAL_MATCH_QUERY"

        if intent == "INJECTION":
            return INJECTION_ANSWER
        if intent == "UNSUPPORTED":
            return UNSUPPORTED_ANSWER
        if intent == "TOP_SCORER":
            return self._answer_top_scorer(
                facts, current_innings_only=self._is_current_innings_question(normalized_q)
            )
        if intent == "MOST_WICKETS":
            return self._answer_most_wickets(
                facts, current_innings_only=self._is_current_innings_question(normalized_q)
            )
        if intent == "INNINGS_SCORE":
            innings = classified.get("innings") or self._extract_innings_num(normalized_q)
            return self._answer_innings_score(facts, innings)
        if intent == "CURRENT_SCORE":
            innings = self._extract_innings_num(normalized_q)
            if innings is not None:
                return self._answer_innings_score(facts, innings)
            return self._answer_current_score(facts)
        if intent == "RUN_RATE":
            return self._answer_run_rate(facts)
        if intent == "OVER_RUNS":
            return self._answer_over_runs(facts, classified["over_num"])
        if intent == "PLAYER_STATS":
            return self._answer_player_stats(facts, classified["player"])
        if intent == "FALL_OF_WICKETS":
            return self._answer_fall_of_wickets(facts)
        if intent == "BOUNDARIES":
            return self._answer_boundaries(facts)
        return UNSUPPORTED_ANSWER

    @staticmethod
    def _cards(
        facts: dict[str, Any], field: str, current_only: bool = False,
    ) -> list[dict[str, Any]]:
        """The engine groups each scorecard by innings, keyed by '1' and '2'."""
        current = facts["current_innings"]
        return [
            {**row, "innings": innings}
            for innings in range(current if current_only else 1, current + 1)
            for row in facts[field][str(innings)]
        ]

    @staticmethod
    def _is_current_innings_question(normalized_q: str) -> bool:
        """True only when the question explicitly scopes to the innings in progress.

        Default behaviour for "who is the best batter?" is to consider every
        innings of the current game, because as soon as innings 2 begins the
        current-innings-only view is almost entirely 0-run batters.
        """
        return bool(
            re.search(
                r"this\s+innings|current\s+innings|in\s+this\s+(?:innings|inning)"
                r"|this\s+inning\b",
                normalized_q,
            )
        )

    def _answer_top_scorer(
        self, facts: dict[str, Any], *, current_innings_only: bool = False,
    ) -> str:
        batters = self._cards(facts, "batters", current_innings_only)
        if not batters:
            return "No batting figures are available yet."

        def rank(row: dict[str, Any]) -> tuple[int, float, int]:
            return row["runs"], row["strike_rate"], -row["balls"]

        top = max(batters, key=rank)
        runs, balls = top["runs"], top["balls"]
        if runs == 0:
            return "No batter has scored a run yet, so there is no top scorer."
        leaders = [row["name"] for row in batters if rank(row) == rank(top)]
        figures = f"{runs} runs off {balls} balls"
        if len(leaders) > 1:
            return f"{', '.join(leaders)} are tied as top scorers with {figures}."
        scope = "" if current_innings_only else f" (innings {top['innings']})"
        return f"{top['name']} is the top scorer with {figures}{scope}."

    def _answer_most_wickets(
        self, facts: dict[str, Any], *, current_innings_only: bool = False,
    ) -> str:
        bowlers = self._cards(facts, "bowlers", current_innings_only)
        if not bowlers:
            return "No bowling figures are available yet."

        def rank(row: dict[str, Any]) -> tuple[int, float, int]:
            return row["wickets"], -row["economy"], -row["runs"]

        top = max(bowlers, key=rank)
        wickets = top["wickets"]
        if wickets == 0:
            return "No wickets have been taken yet, so there is no leading wicket-taker."
        leaders = [row["name"] for row in bowlers if rank(row) == rank(top)]
        label = "wicket" if wickets == 1 else "wickets"
        if len(leaders) > 1:
            return f"{', '.join(leaders)} are tied for the most wickets with {wickets} each."
        scope = "" if current_innings_only else f" (innings {top['innings']})"
        return (
            f"{top['name']} has the most wickets with {wickets} {label}, "
            f"conceding {top['runs']} runs{scope}."
        )

    def _answer_current_score(self, facts: dict[str, Any]) -> str:
        innings = facts["current_innings"]
        board = facts["scoreboards"][str(innings)]
        return (
            f"{board['batting_team']} are {board['runs']}/{board['wickets']} "
            f"after {board['overs']} overs in innings {innings}."
        )

    def _extract_innings_num(self, normalized_q: str) -> int | None:
        if re.search(
            r"\b(?:first|1st)\s+innings\b|\binnings\s*(?:1|one)\b",
            normalized_q,
        ):
            return 1
        if re.search(
            r"\b(?:second|2nd)\s+innings\b|\binnings\s*(?:2|two)\b",
            normalized_q,
        ):
            return 2
        return None

    def _answer_innings_score(self, facts: dict[str, Any], innings: int | None) -> str:
        if innings not in (1, 2):
            return UNSUPPORTED_ANSWER
        current = int(facts.get("current_innings") or 1)
        boards = facts.get("scoreboards") or {}
        board = boards.get(str(innings)) if isinstance(boards, dict) else None
        if not isinstance(board, dict) or (
            innings > current
            and int(board.get("legal_balls") or 0) == 0
            and int(board.get("runs") or 0) == 0
        ):
            return f"Innings {innings} has not started yet."
        batting = board.get("batting_team") or "The batting side"
        runs = int(board.get("runs") or 0)
        wickets = int(board.get("wickets") or 0)
        overs = board.get("overs") or "0.0"
        if innings < current:
            return (
                f"{batting} finished innings {innings} at {runs}/{wickets} "
                f"after {overs} overs."
            )
        return (
            f"{batting} are {runs}/{wickets} after {overs} overs in innings {innings}."
        )

    def _answer_run_rate(self, facts: dict[str, Any]) -> str:
        board = facts["scoreboards"][str(facts["current_innings"])]
        answer = f"{board['batting_team']} are scoring at {board['run_rate']} runs per over."
        if board["required_run_rate"] is not None:
            answer += f" Required run rate is {board['required_run_rate']}."
        return answer

    def _extract_over_num(self, normalized_q: str) -> int | None:
        match = re.search(r"\bover\s*(\d+)\b", normalized_q)
        if match:
            return int(match.group(1))
        match = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+over\b", normalized_q)
        if match:
            return int(match.group(1))
        return None

    def _answer_over_runs(self, facts: dict[str, Any], over_num: int) -> str:
        innings = facts["current_innings"]
        for row in facts["over_totals"][str(innings)]:
            if row["over"] == over_num:
                return f"Over {over_num} of innings {innings} produced {row['runs']} runs."
        return f"No deliveries have been recorded for over {over_num} in innings {innings} yet."

    def _match_player_name(self, normalized_q: str, facts: dict[str, Any]) -> str | None:
        names = {row["name"] for field in ("batters", "bowlers") for row in self._cards(facts, field)}
        unique_names = sorted(names, key=len, reverse=True)
        for name in unique_names:
            if name.lower() in normalized_q:
                return name

        token_owners: dict[str, set[str]] = {}
        for name in unique_names:
            for token in re.split(r"[\s.]+", name.lower()):
                if len(token) >= 3:
                    token_owners.setdefault(token, set()).add(name)
        for token, owners in token_owners.items():
            if len(owners) == 1 and re.search(rf"\b{re.escape(token)}\b", normalized_q):
                return next(iter(owners))
        return None

    def _answer_player_stats(self, facts: dict[str, Any], player: str) -> str:
        parts = []
        for row in self._cards(facts, "batters"):
            if row["name"] == player:
                parts.append(f"{player} has scored {row['runs']} runs from {row['balls']} balls.")
        for row in self._cards(facts, "bowlers"):
            if row["name"] == player:
                label = "wicket" if row["wickets"] == 1 else "wickets"
                parts.append(f"{player} has taken {row['wickets']} {label} and conceded {row['runs']} runs.")
        return " ".join(parts) or UNSUPPORTED_ANSWER

    def _answer_fall_of_wickets(self, facts: dict[str, Any]) -> str:
        rows = facts["fall_of_wickets"][str(facts["current_innings"])]
        if not rows:
            return "No wickets have fallen in this innings yet."
        return "Fall of wickets: " + ", ".join(
            f"{row['wicket']}-{row['runs']} ({row['batter']}, {row['overs']})"
            for row in rows
        ) + "."

    def _answer_boundaries(self, facts: dict[str, Any]) -> str:
        batters = self._cards(facts, "batters")
        fours = sum(row["fours"] for row in batters)
        sixes = sum(row["sixes"] for row in batters)
        total = fours + sixes
        four_label = "four" if fours == 1 else "fours"
        six_label = "six" if sixes == 1 else "sixes"
        boundary_label = "boundary" if total == 1 else "boundaries"
        return f"This match has {total} {boundary_label}: {fours} {four_label} and {sixes} {six_label}."


ai_service = AIService()


def schedule_commentary(ball_data: dict) -> None:
    """Module-level alias so callers can use either the singleton or the module."""
    ai_service.schedule_commentary(ball_data)


async def moderate_chat_text(text: str) -> tuple[bool, str]:
    return await ai_service.moderate_chat_text(text)


async def answer_match_question(db: AsyncSession, redis, match_id: str, question: str) -> str:
    return await ai_service.answer_match_question(db, redis, match_id, question)
