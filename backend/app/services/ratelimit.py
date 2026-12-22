"""Atomic Redis Lua sliding-window limiter with an in-memory fallback."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import defaultdict, deque
from typing import Optional

from app.db import get_redis

CHAT_LIMIT = 5
CHAT_WINDOW_SECONDS = 10.0

_LUA_SLIDING_WINDOW = """
local key = KEYS[1]
local now = tonumber(ARGV[1])
local window = tonumber(ARGV[2])
local limit = tonumber(ARGV[3])
local member = ARGV[4]
local cutoff = now - window
redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local count = redis.call('ZCARD', key)
if count >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  local retry = window
  if oldest[2] then
    retry = window - (now - tonumber(oldest[2]))
    if retry < 0 then
      retry = 0
    end
  end
  return {0, tostring(retry)}
end
redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, math.floor(window * 1000) + 1000)
return {1, '0'}
"""

_memory_hits: dict[str, deque[float]] = defaultdict(deque)
_memory_lock = asyncio.Lock()
_script = None
_script_client_id: Optional[int] = None


def chat_rate_limit_key(match_id: str, user_id: int | str) -> str:
    return f"ratelimit:chat:{match_id}:{user_id}"


async def _memory_check(key: str, limit: int, window: float) -> tuple[bool, float]:
    now = time.monotonic()
    async with _memory_lock:
        hits = _memory_hits[key]
        cutoff = now - window
        while hits and hits[0] <= cutoff:
            hits.popleft()
        if len(hits) >= limit:
            retry_after = max(0.0, window - (now - hits[0]))
            return False, retry_after
        hits.append(now)
        return True, 0.0


async def _redis_check(redis, key: str, limit: int, window: float) -> tuple[bool, float]:
    global _script, _script_client_id
    now = time.time()
    member = f"{now:.6f}:{uuid.uuid4().hex}"
    client_id = id(redis)
    if _script is None or _script_client_id != client_id:
        _script = redis.register_script(_LUA_SLIDING_WINDOW)
        _script_client_id = client_id
    result = await _script(keys=[key], args=[now, window, limit, member])
    allowed = int(result[0]) == 1
    retry_after = float(result[1]) if len(result) > 1 else 0.0
    return allowed, retry_after


async def check_chat_rate_limit(
    match_id: str,
    user_id: int | str,
    *,
    limit: int = CHAT_LIMIT,
    window: float = CHAT_WINDOW_SECONDS,
) -> tuple[bool, float]:
    """Return ``(allowed, retry_after_seconds)`` for 5 chats / 10 seconds."""
    key = chat_rate_limit_key(match_id, user_id)
    redis = None
    try:
        redis = await get_redis()
    except Exception:
        redis = None

    if redis is not None:
        try:
            return await _redis_check(redis, key, limit, window)
        except Exception:
            pass
    return await _memory_check(key, limit, window)
