"""Multi-provider free-tier AI router for commentary, chat moderation, and Ask the Match."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import AsyncSessionLocal
from app.models import Ball, Game, Match
from app.services.cricket_engine import compute_verified_match_facts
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
OPENROUTER_MODELS = (
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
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
    "ask_general": ASK_PROVIDER_ORDER,
}

TASK_MODEL_OVERRIDES: dict[tuple[str, str], tuple[str, ...]] = {
    ("ask_intent", "groq"): GROQ_ASK_MODELS,
    ("ask_general", "groq"): GROQ_ASK_MODELS,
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


def local_abuse_prefilter(text: str) -> bool:
    """Return True when the message is obvious abuse and should be blocked."""
    if not isinstance(text, str) or not text.strip():
        return False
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


def factual_commentary_fallback(ball_data: dict[str, Any]) -> str:
    over_num = ball_data.get("over_num", "?")
    ball_in_over = ball_data.get("ball_in_over", "?")
    striker = ball_data.get("striker") or "The batter"
    bowler = ball_data.get("bowler") or "the bowler"
    runs = int(ball_data.get("runs_off_bat") or 0)
    extras = int(ball_data.get("extras") or 0)
    extra_type = (ball_data.get("extra_type") or "none").lower()
    is_wicket = bool(ball_data.get("is_wicket"))
    wicket_type = ball_data.get("wicket_type")
    dismissed = ball_data.get("dismissed_batter")

    parts = [f"{over_num}.{ball_in_over}: {striker} faces {bowler}."]
    if extra_type and extra_type != "none":
        extra_label = {
            "wide": "wide",
            "noball": "no-ball",
            "bye": "bye",
            "legbye": "leg-bye",
        }.get(extra_type, extra_type)
        parts.append(f"{extra_label.capitalize()} for {extras} extra(s).")
        if runs:
            parts.append(f"{runs} run(s) off the bat.")
    elif runs == 0:
        parts.append("No run off the bat.")
    elif runs == 1:
        parts.append("1 run off the bat.")
    else:
        parts.append(f"{runs} runs off the bat.")

    if is_wicket:
        who = dismissed or striker
        if wicket_type:
            parts.append(f"Wicket: {who} is out ({wicket_type}).")
        else:
            parts.append(f"Wicket: {who} is out.")
    return " ".join(parts)


def _extract_json_object(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", stripped, flags=re.DOTALL)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        return None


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
            headers={"Content-Type": "application/json"},
            payload=payload,
            timeout=timeout,
            params={"key": key},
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
            models: tuple[str, ...] = TASK_MODEL_OVERRIDES.get((purpose, "gemini"), GEMINI_MODELS)
        elif name == "groq":
            models = TASK_MODEL_OVERRIDES.get((purpose, "groq"), GROQ_MODELS)
        elif name == "openrouter":
            models = TASK_MODEL_OVERRIDES.get((purpose, "openrouter"), OPENROUTER_MODELS)
        else:
            return None

        for model in models:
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
                logger.info("AI provider %s/%s unavailable: %s", name, model, exc)
                continue
            except Exception as exc:  # noqa: BLE001 — provider isolation
                logger.info("AI provider %s/%s error: %s", name, model, exc)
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
                    logger.info("AI provider %s failed: %s", name, exc)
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
        if re.search(
            r"current score|what(?:'s| is) the score|score now|team score|how many runs (?:has|have) (?:the )?(?:team|india|australia)",
            q,
        ):
            return {"intent": "CURRENT_SCORE"}
        if player and re.search(
            r"how many|stats?|runs|wickets|score|figures|balls|strike",
            q,
        ):
            return {"intent": "PLAYER_STATS", "player": player}
        if re.search(r"\bscore\b|\bscoreboard\b", q):
            return {"intent": "CURRENT_SCORE"}
        if player:
            return {"intent": "PLAYER_STATS", "player": player}
        return {"intent": "GENERAL_MATCH_QUERY"}

    async def _classify_intent(self, question: str, facts: dict[str, Any]) -> dict[str, Any]:
        keyword = self.classify_intent_keywords(question, facts)
        if keyword["intent"] in {"INJECTION", "UNSUPPORTED"}:
            return keyword
        if not self.has_any_provider():
            return keyword

        compact_facts = self._compact_facts(facts)
        system = (
            "Classify a cricket Ask-the-Match question. Return ONLY JSON with keys "
            "intent, player, over_num. "
            "intent must be one of: TOP_SCORER, MOST_WICKETS, CURRENT_SCORE, RUN_RATE, "
            "OVER_RUNS, PLAYER_STATS, FALL_OF_WICKETS, BOUNDARIES, GENERAL_MATCH_QUERY, UNSUPPORTED. "
            "Use UNSUPPORTED for weather, career stats, predictions, other matches, or anything "
            "not present in the current match data. "
            "player is a player name from the facts or null. over_num is an integer or null. "
            "Do not answer the question."
        )
        user = json.dumps({"question": question, "facts_index": compact_facts}, default=str)
        raw = await self.complete(
            purpose="ask",
            system=system,
            user=user,
            timeout=TIMEOUT_ASK,
            temperature=0.0,
            max_tokens=80,
        )
        parsed = _extract_json_object(raw or "")
        if not parsed:
            return keyword
        intent = str(parsed.get("intent") or "").strip().upper()
        allowed = {
            "TOP_SCORER",
            "MOST_WICKETS",
            "CURRENT_SCORE",
            "RUN_RATE",
            "OVER_RUNS",
            "PLAYER_STATS",
            "FALL_OF_WICKETS",
            "BOUNDARIES",
            "GENERAL_MATCH_QUERY",
            "UNSUPPORTED",
        }
        if intent not in allowed:
            return keyword
        result: dict[str, Any] = {"intent": intent}
        player = parsed.get("player") or keyword.get("player")
        if player:
            player = str(player)
            # Only accept a player that actually appears in verified match facts;
            # otherwise keep the deterministic keyword match (which is facts-derived).
            if self._player_in_facts(player, facts):
                result["player"] = player
            elif keyword.get("player"):
                result["player"] = str(keyword["player"])
        over_num = parsed.get("over_num")
        if over_num is None:
            over_num = keyword.get("over_num")
        if over_num is not None:
            try:
                parsed_over = int(over_num)
            except (TypeError, ValueError):
                parsed_over = None
            if parsed_over is not None:
                limit = int(self._match_meta(facts).get("overs_limit") or 0)
                if parsed_over >= 1 and (limit <= 0 or parsed_over <= limit):
                    result["over_num"] = parsed_over
        if intent == "GENERAL_MATCH_QUERY" and keyword["intent"] not in {
            "GENERAL_MATCH_QUERY",
            "INJECTION",
        }:
            # Prefer a clear deterministic keyword intent over a vague LLM label.
            return keyword
        if intent == "PLAYER_STATS" and not result.get("player"):
            # A player question we cannot ground is safer answered from score facts.
            return {"intent": "CURRENT_SCORE"}
        return result

    async def _answer_from_facts(
        self,
        facts: dict[str, Any],
        balls: list[Any],
        question: str,
        normalized_q: str,
    ) -> str:
        if self._is_injection(normalized_q):
            return INJECTION_ANSWER
        if self._is_unsupported(normalized_q):
            return UNSUPPORTED_ANSWER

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
        if intent == "CURRENT_SCORE":
            return self._answer_current_score(facts)
        if intent == "RUN_RATE":
            return self._answer_run_rate(facts)
        if intent == "OVER_RUNS":
            over_num = classified.get("over_num") or self._extract_over_num(normalized_q)
            return self._answer_over_runs(facts, over_num)
        if intent == "PLAYER_STATS":
            player = classified.get("player") or self._match_player_name(normalized_q, facts)
            if player and not self._player_in_facts(player, facts):
                # Never echo a player the model invented; fall back to score facts.
                return UNSUPPORTED_ANSWER
            return self._answer_player_stats(facts, player)
        if intent == "FALL_OF_WICKETS":
            return self._answer_fall_of_wickets(facts)
        if intent == "BOUNDARIES":
            return self._answer_boundaries(facts, balls)
        return await self._answer_general(facts, question)

    def _as_records(
        self,
        value: Any,
        *,
        current_innings: int | None = None,
        prefer_current: bool = False,
    ) -> list[dict[str, Any]]:
        if value is None:
            return []
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
        if not isinstance(value, dict):
            return []

        innings_lists = any(isinstance(item, list) for item in value.values())
        if innings_lists:
            records: list[dict[str, Any]] = []
            keys: list[Any]
            if prefer_current and current_innings is not None:
                preferred = value.get(str(current_innings), value.get(current_innings))
                if isinstance(preferred, list) and preferred:
                    keys = [str(current_innings) if str(current_innings) in value else current_innings]
                else:
                    keys = list(value.keys())
            else:
                keys = list(value.keys())
            for key in keys:
                items = value.get(key)
                if items is None and str(key).isdigit():
                    items = value.get(int(key))
                if not isinstance(items, list):
                    continue
                innings = None
                try:
                    innings = int(key)
                except (TypeError, ValueError):
                    innings = None
                for item in items:
                    if isinstance(item, dict):
                        row = dict(item)
                        if innings is not None:
                            row.setdefault("innings", innings)
                        records.append(row)
            return records

        records = []
        for key, item in value.items():
            if isinstance(item, dict):
                row = dict(item)
                row.setdefault("name", row.get("batter") or row.get("bowler") or key)
                if "innings" not in row and str(key).isdigit():
                    row["innings"] = int(key)
                records.append(row)
        return records

    def _batters(self, facts: dict[str, Any], *, prefer_current: bool = False) -> list[dict[str, Any]]:
        return self._as_records(
            facts.get("batters"),
            current_innings=facts.get("current_innings"),
            prefer_current=prefer_current,
        )

    def _bowlers(self, facts: dict[str, Any], *, prefer_current: bool = False) -> list[dict[str, Any]]:
        return self._as_records(
            facts.get("bowlers"),
            current_innings=facts.get("current_innings"),
            prefer_current=prefer_current,
        )

    def _scoreboards(self, facts: dict[str, Any]) -> list[dict[str, Any]]:
        raw = facts.get("scoreboards")
        if isinstance(raw, dict):
            boards = []
            for key, item in raw.items():
                if isinstance(item, dict):
                    row = dict(item)
                    if "innings" not in row:
                        try:
                            row["innings"] = int(key)
                        except (TypeError, ValueError):
                            row["innings"] = facts.get("current_innings")
                    boards.append(row)
            return boards
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
        if isinstance(facts.get("scoreboard"), dict):
            return [facts["scoreboard"]]
        return []

    def _current_scoreboard(self, facts: dict[str, Any]) -> dict[str, Any]:
        boards = self._scoreboards(facts)
        current = facts.get("current_innings")
        for board in boards:
            try:
                if int(board.get("innings")) == int(current):
                    return board
            except (TypeError, ValueError):
                if board.get("innings") == current:
                    return board
        return boards[-1] if boards else {}

    def _match_meta(self, facts: dict[str, Any]) -> dict[str, Any]:
        match = facts.get("match")
        return match if isinstance(match, dict) else {}

    def _player_name(self, row: dict[str, Any]) -> str:
        return str(row.get("name") or row.get("batter") or row.get("bowler") or "Unknown")

    def _numeric(self, row: dict[str, Any], *keys: str, default: float = 0) -> float:
        for key in keys:
            if row.get(key) is not None:
                try:
                    return float(row[key])
                except (TypeError, ValueError):
                    continue
        return default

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

    def _innings_label(self, row: dict[str, Any]) -> str | None:
        innings = row.get("innings")
        try:
            return f"innings {int(innings)}"
        except (TypeError, ValueError):
            return None

    def _answer_top_scorer(
        self,
        facts: dict[str, Any],
        *,
        current_innings_only: bool = False,
    ) -> str:
        """Top run scorer across every innings of the current game by default.

        Scoping to ``current_innings`` only happens when the question explicitly
        asks about "this innings" / "current innings"; otherwise innings 2
        starting would hide the real top scorer from innings 1.
        """
        batters = self._batters(facts, prefer_current=current_innings_only)
        if not batters:
            return "No batting figures are available yet."

        # A batter with runs always beats a batter with none: never report a
        # 0-run innings-2 batter while someone in this game has actually scored.
        scored = [row for row in batters if self._numeric(row, "runs") > 0]
        pool = scored or [
            row for row in batters if self._numeric(row, "balls", "balls_faced") > 0
        ] or batters

        best = max(self._numeric(row, "runs") for row in pool)
        leaders = [row for row in pool if self._numeric(row, "runs") == best]

        # Tie-break on strike rate, then on fewer balls faced, so the better
        # innings is named rather than whichever row happened to come first.
        leaders.sort(
            key=lambda row: (
                -self._numeric(row, "strike_rate", default=-1.0),
                self._numeric(row, "balls", "balls_faced", default=float("inf")),
            )
        )

        runs = int(best)
        top = leaders[0]
        balls = int(self._numeric(top, "balls", "balls_faced"))
        innings_label = self._innings_label(top)

        if runs == 0:
            return "No batter has scored a run yet, so there is no top scorer."

        # True ties: same runs AND same balls faced (identical innings).
        tied = [
            row
            for row in leaders[1:]
            if self._numeric(row, "balls", "balls_faced") == balls
        ]
        if tied:
            names = ", ".join(
                f"{self._player_name(row)} ({runs} runs off {balls} balls)"
                for row in [top, *tied]
            )
            return f"{names} are tied as top scorers with {runs} runs off {balls} balls."

        answer = f"{self._player_name(top)} is the top scorer with {runs} runs off {balls} balls"
        if innings_label and not current_innings_only:
            answer += f" ({innings_label})"
        return answer + "."

    def _answer_most_wickets(
        self,
        facts: dict[str, Any],
        *,
        current_innings_only: bool = False,
    ) -> str:
        """Most wickets across every innings of the current game by default."""
        bowlers = self._bowlers(facts, prefer_current=current_innings_only)
        if not bowlers:
            return "No bowling figures are available yet."

        # Prefer bowlers who actually bowled over empty placeholder cards.
        active = [
            row
            for row in bowlers
            if self._numeric(row, "wickets") > 0
            or self._numeric(row, "legal_balls", "balls") > 0
        ]
        pool = active or bowlers

        best = max(self._numeric(row, "wickets") for row in pool)
        if best <= 0:
            return "No wickets have been taken yet, so there is no leading wicket-taker."

        leaders = [row for row in pool if self._numeric(row, "wickets") == best]
        # Tie-break on the cheaper spell (economy, then runs conceded).
        leaders.sort(
            key=lambda row: (
                self._numeric(row, "economy", default=float("inf")),
                self._numeric(row, "runs", "runs_conceded", default=float("inf")),
            )
        )

        wickets = int(best)
        label = "wicket" if wickets == 1 else "wickets"
        top = leaders[0]
        conceded = int(self._numeric(top, "runs", "runs_conceded"))
        innings_label = self._innings_label(top)

        # True ties: same wickets AND same runs conceded.
        tied = [
            row
            for row in leaders[1:]
            if self._numeric(row, "runs", "runs_conceded") == conceded
        ]
        if tied:
            names = ", ".join(
                f"{self._player_name(row)} ({wickets} {label}, "
                f"{int(self._numeric(row, 'runs', 'runs_conceded'))} runs conceded)"
                for row in [top, *tied]
            )
            return f"{names} are tied for the most wickets."

        answer = (
            f"{self._player_name(top)} has the most wickets with {wickets} {label}, "
            f"conceding {conceded} runs"
        )
        if innings_label and not current_innings_only:
            answer += f" ({innings_label})"
        return answer + "."

    def _answer_current_score(self, facts: dict[str, Any]) -> str:
        board = self._current_scoreboard(facts)
        meta = self._match_meta(facts)
        batting = board.get("batting_team") or meta.get("team_a") or "The batting side"
        runs = int(self._numeric(board, "runs"))
        wickets = int(self._numeric(board, "wickets"))
        overs = board.get("overs")
        if overs is None:
            legal = int(self._numeric(board, "legal_balls"))
            overs = f"{legal // 6}.{legal % 6}"
        innings = board.get("innings") or facts.get("current_innings") or 1
        return f"{batting} are {runs}/{wickets} after {overs} overs in innings {innings}."

    def _answer_run_rate(self, facts: dict[str, Any]) -> str:
        board = self._current_scoreboard(facts)
        rate = board.get("run_rate")
        if rate is None:
            runs = self._numeric(board, "runs")
            legal = self._numeric(board, "legal_balls")
            rate = round(runs * 6 / legal, 2) if legal else 0.0
        batting = board.get("batting_team") or "The batting side"
        extra = ""
        if board.get("required_run_rate") is not None:
            extra = f" Required run rate is {board.get('required_run_rate')}."
        return f"{batting} are scoring at {rate} runs per over.{extra}"

    def _extract_over_num(self, normalized_q: str) -> int | None:
        match = re.search(r"\bover\s*(\d+)\b", normalized_q)
        if match:
            return int(match.group(1))
        match = re.search(r"\b(\d+)(?:st|nd|rd|th)\s+over\b", normalized_q)
        if match:
            return int(match.group(1))
        return None

    def _over_totals(self, facts: dict[str, Any]) -> list[dict[str, Any]]:
        raw = facts.get("over_totals")
        rows = self._as_records(raw)
        normalized = []
        for row in rows:
            item = dict(row)
            item.setdefault("over_num", item.get("over"))
            normalized.append(item)
        return normalized

    def _answer_over_runs(self, facts: dict[str, Any], over_num: int | None) -> str:
        if over_num is None:
            return "Please specify which over you want the run total for."
        current = facts.get("current_innings")
        matches = []
        for row in self._over_totals(facts):
            try:
                row_over = int(row.get("over_num") or row.get("over") or 0)
            except (TypeError, ValueError):
                continue
            if row_over != int(over_num):
                continue
            if current is not None and row.get("innings") not in (None, current):
                # Prefer current innings, but keep other innings as fallback.
                matches.append(row)
                continue
            matches.append(row)
        if not matches:
            return f"No deliveries have been recorded for over {over_num} yet."
        preferred = [
            row
            for row in matches
            if current is None or row.get("innings") in (None, current)
        ] or matches
        row = preferred[-1]
        runs = int(self._numeric(row, "runs", "total", "over_runs"))
        innings = row.get("innings")
        if innings:
            return f"Over {over_num} of innings {innings} produced {runs} runs."
        return f"Over {over_num} produced {runs} runs."

    def _known_player_names(self, facts: dict[str, Any]) -> list[str]:
        names: list[str] = []
        for row in self._batters(facts) + self._bowlers(facts):
            name = self._player_name(row)
            if name and name != "Unknown":
                names.append(name)
        return sorted(set(names), key=len, reverse=True)

    def _player_in_facts(self, player: str, facts: dict[str, Any]) -> bool:
        """True only when the named player appears in verified match facts."""
        needle = (player or "").strip().lower()
        if not needle:
            return False
        for name in self._known_player_names(facts):
            lowered = name.lower()
            if needle == lowered or needle in lowered or lowered in needle:
                return True
        return False

    def _match_player_name(self, normalized_q: str, facts: dict[str, Any]) -> str | None:
        unique_names = self._known_player_names(facts)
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

    def _answer_player_stats(self, facts: dict[str, Any], player: str | None) -> str:
        if not player:
            return "I could not match that question to a player in this match."
        needle = player.lower()
        batting_rows = [
            row
            for row in self._batters(facts)
            if needle in self._player_name(row).lower() or self._player_name(row).lower() in needle
        ]
        bowling_rows = [
            row
            for row in self._bowlers(facts)
            if needle in self._player_name(row).lower() or self._player_name(row).lower() in needle
        ]
        batting = None
        if batting_rows:
            batting = {
                "name": self._player_name(batting_rows[0]),
                "runs": sum(int(self._numeric(row, "runs")) for row in batting_rows),
                "balls": sum(int(self._numeric(row, "balls", "balls_faced")) for row in batting_rows),
            }
        bowling = None
        if bowling_rows:
            bowling = {
                "name": self._player_name(bowling_rows[0]),
                "wickets": sum(int(self._numeric(row, "wickets")) for row in bowling_rows),
                "runs": sum(int(self._numeric(row, "runs", "runs_conceded")) for row in bowling_rows),
            }
        if batting is None and bowling is None:
            return f"{player} does not appear in the verified figures for this match."
        parts: list[str] = []
        display = self._player_name(batting or bowling or {"name": player})
        if batting is not None:
            runs = int(self._numeric(batting, "runs"))
            faced = batting.get("balls") or batting.get("balls_faced")
            bit = f"{display} has scored {runs} runs"
            if faced is not None:
                bit += f" from {int(faced)} balls"
            parts.append(bit)
        if bowling is not None:
            wickets = int(self._numeric(bowling, "wickets"))
            conceded = bowling.get("runs") or bowling.get("runs_conceded")
            bit = f"{display} has taken {wickets} wicket(s)"
            if conceded is not None:
                bit += f" and conceded {int(conceded)} runs"
            parts.append(bit)
        return ". ".join(parts) + "."

    def _answer_fall_of_wickets(self, facts: dict[str, Any]) -> str:
        rows = self._as_records(
            facts.get("fall_of_wickets"),
            current_innings=facts.get("current_innings"),
            prefer_current=True,
        )
        if not rows:
            return "No wickets have fallen in this match yet."
        bits = []
        for index, row in enumerate(rows, start=1):
            wicket_no = row.get("wicket") or row.get("wicket_number") or index
            score = row.get("score") if row.get("score") is not None else row.get("runs")
            batter = row.get("batter") or row.get("dismissed_batter") or row.get("name")
            over = row.get("over") or row.get("overs")
            piece = f"{wicket_no}"
            if score is not None:
                piece += f"-{score}"
            if batter:
                piece += f" ({batter}"
                if over:
                    piece += f", {over}"
                piece += ")"
            bits.append(piece)
        return "Fall of wickets: " + ", ".join(bits) + "."

    def _answer_boundaries(self, facts: dict[str, Any], balls: list[Any]) -> str:
        fours = 0
        sixes = 0
        found = False
        for row in self._batters(facts):
            if row.get("fours") is not None or row.get("sixes") is not None:
                found = True
                fours += int(self._numeric(row, "fours"))
                sixes += int(self._numeric(row, "sixes"))
        if not found:
            for ball in balls:
                extra_type = getattr(ball, "extra_type", None) or "none"
                runs = int(getattr(ball, "runs_off_bat", 0) or 0)
                if extra_type in ("wide",):
                    continue
                if runs == 4:
                    fours += 1
                elif runs == 6:
                    sixes += 1
        total = fours + sixes
        four_label = "four" if fours == 1 else "fours"
        six_label = "six" if sixes == 1 else "sixes"
        boundary_label = "boundary" if total == 1 else "boundaries"
        return f"This match has {total} {boundary_label}: {fours} {four_label} and {sixes} {six_label}."

    def _compact_facts(self, facts: dict[str, Any]) -> dict[str, Any]:
        return {
            "match": facts.get("match"),
            "game_id": facts.get("game_id"),
            "current_innings": facts.get("current_innings"),
            "scoreboards": facts.get("scoreboards") or facts.get("scoreboard"),
            "batters": facts.get("batters"),
            "bowlers": facts.get("bowlers"),
            "over_totals": facts.get("over_totals"),
            "fall_of_wickets": facts.get("fall_of_wickets"),
            "recent_balls": facts.get("recent_balls"),
        }

    @staticmethod
    def _numbers_in(value: Any) -> set[str]:
        """Collect every numeric literal present in a facts structure."""
        found: set[str] = set()

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                for item in node.values():
                    walk(item)
            elif isinstance(node, (list, tuple)):
                for item in node:
                    walk(item)
            elif isinstance(node, bool):
                return
            elif isinstance(node, (int, float)):
                found.add(str(int(node)) if float(node).is_integer() else str(node))
            elif isinstance(node, str):
                for token in re.findall(r"\d+(?:\.\d+)?", node):
                    found.add(token)

        walk(value)
        return found

    def _ground_general_answer(
        self,
        answer: str,
        facts: dict[str, Any],
    ) -> str:
        """Reject an LLM answer that cites numbers absent from verified facts."""
        allowed = self._numbers_in(self._compact_facts(facts))
        allowed.update({str(int(n)) for n in allowed if re.fullmatch(r"\d+\.0", n)})
        allowed.update({"1", "2", "3", "4", "5", "6", "10"})  # cricket constants
        for token in re.findall(r"\d+(?:\.\d+)?", answer):
            if token not in allowed:
                logger.info("General answer rejected: ungrounded number %s", token)
                return UNSUPPORTED_ANSWER
        return answer

    async def _answer_general(self, facts: dict[str, Any], question: str) -> str:
        compact = self._compact_facts(facts)
        if not self.has_any_provider():
            return self._answer_current_score(facts)

        system = (
            "You answer questions about a live cricket match using ONLY the verified facts JSON. "
            "Do not invent numbers, players, shot types, weather, career stats, or future outcomes. "
            "If the facts do not contain the answer, reply exactly: "
            f"{UNSUPPORTED_ANSWER} "
            "Keep the answer to one or two sentences. Use only numbers that appear in the facts."
        )
        user = json.dumps({"question": question, "facts": compact}, default=str)
        text = await self.complete(
            purpose="ask",
            system=system,
            user=user,
            timeout=TIMEOUT_ASK,
            temperature=0.0,
            max_tokens=180,
        )
        cleaned = _clean_model_text(text)
        if not cleaned:
            return self._answer_current_score(facts)
        if UNSUPPORTED_ANSWER.lower() in cleaned.lower():
            return UNSUPPORTED_ANSWER
        return self._ground_general_answer(cleaned, facts)


ai_service = AIService()


def schedule_commentary(ball_data: dict) -> None:
    """Module-level alias so callers can use either the singleton or the module."""
    ai_service.schedule_commentary(ball_data)


async def moderate_chat_text(text: str) -> tuple[bool, str]:
    return await ai_service.moderate_chat_text(text)


async def answer_match_question(db: AsyncSession, redis, match_id: str, question: str) -> str:
    return await ai_service.answer_match_question(db, redis, match_id, question)
