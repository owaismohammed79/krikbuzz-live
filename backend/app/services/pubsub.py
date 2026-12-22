"""Redis Pub/Sub fan-out with an in-process fallback for offline tests.

Design notes
------------
* Every broadcast payload is serialized **once** (``serialize_event``) before it
  reaches any subscriber queue, so fan-out cost is one ``json.dumps`` per event
  regardless of client count.
* Subscriber queues are bounded (``QUEUE_MAXSIZE``). A client that cannot keep
  up is disconnected via ``CLOSE_SENTINEL`` instead of blocking the publisher,
  so one stalled socket never delays delivery to the other clients.
* Redis is optional. When it is missing, unreachable, or its listener dies, the
  manager degrades to direct in-process fan-out for that channel.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from typing import Any

from app.db import get_redis

logger = logging.getLogger(__name__)

QUEUE_MAXSIZE = 256
CLOSE_SENTINEL = "__pubsub_closed__"
SUBSCRIBE_TIMEOUT_SECONDS = 2.0


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def serialize_event(payload: dict) -> str:
    return json.dumps(payload, default=_json_default, separators=(",", ":"), ensure_ascii=False)


class PubSubManager:
    """Fan-out hub for match channels.

    When Redis is reachable, events are published once to ``match:{match_id}``
    and a per-channel listener copies frames into bounded subscriber queues.
    When Redis is unavailable (or its listener cannot be established), publish
    writes directly into those queues.
    """

    def __init__(self) -> None:
        self._queues: dict[str, set[asyncio.Queue[str]]] = defaultdict(set)
        self._closed: set[asyncio.Queue[str]] = set()
        self._listeners: dict[str, asyncio.Task[None]] = {}
        self._pubsubs: dict[str, Any] = {}
        self._ready: dict[str, asyncio.Event] = {}
        # Channels where the Redis listener is known-bad; publish locally.
        self._local_fallback: set[str] = set()
        self._lock = asyncio.Lock()

    def _channel(self, match_id: str) -> str:
        return f"match:{match_id}"

    def _enqueue(self, queue: asyncio.Queue[str], message: str) -> None:
        if queue in self._closed:
            return
        try:
            queue.put_nowait(message)
        except asyncio.QueueFull:
            self._drop_slow_consumer(queue)

    def _drop_slow_consumer(self, queue: asyncio.Queue[str]) -> None:
        """Disconnect a client that fell too far behind, without blocking others."""
        self._closed.add(queue)
        while True:
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        try:
            queue.put_nowait(CLOSE_SENTINEL)
        except asyncio.QueueFull:
            pass

    def _fanout_local(self, match_id: str, message: str) -> None:
        for queue in list(self._queues.get(match_id, ())):
            self._enqueue(queue, message)

    async def _redis_client(self):
        try:
            return await get_redis()
        except Exception:
            return None

    async def _listen(self, match_id: str, pubsub: Any, ready: asyncio.Event) -> None:
        channel = self._channel(match_id)
        try:
            await pubsub.subscribe(channel)
            self._local_fallback.discard(match_id)
            ready.set()
            async for raw in pubsub.listen():
                if not isinstance(raw, dict):
                    continue
                if raw.get("type") != "message":
                    continue
                data = raw.get("data")
                if isinstance(data, bytes):
                    data = data.decode("utf-8")
                if not isinstance(data, str):
                    continue
                self._fanout_local(match_id, data)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Redis pubsub listener failed for %s", match_id)
            self._local_fallback.add(match_id)
            ready.set()
        finally:
            try:
                await pubsub.unsubscribe(channel)
            except Exception:
                pass
            try:
                await pubsub.aclose()
            except Exception:
                pass

    async def _ensure_redis_listener(self, match_id: str) -> bool:
        """Attach a Redis listener for ``match_id``. False means local mode."""
        redis = await self._redis_client()
        if redis is None:
            self._local_fallback.add(match_id)
            return False

        async with self._lock:
            task = self._listeners.get(match_id)
            if task is not None and not task.done():
                ready = self._ready[match_id]
            else:
                try:
                    pubsub = redis.pubsub()
                except Exception:
                    self._local_fallback.add(match_id)
                    return False
                ready = asyncio.Event()
                self._ready[match_id] = ready
                self._pubsubs[match_id] = pubsub
                self._listeners[match_id] = asyncio.create_task(
                    self._listen(match_id, pubsub, ready),
                    name=f"pubsub:{match_id}",
                )

        try:
            await asyncio.wait_for(ready.wait(), timeout=SUBSCRIBE_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            logger.warning("Redis subscribe timed out for match %s; using local fan-out", match_id)
            self._local_fallback.add(match_id)
            return False

        return match_id not in self._local_fallback

    async def _stop_listener_if_idle(self, match_id: str) -> None:
        async with self._lock:
            if self._queues.get(match_id):
                return
            task = self._listeners.pop(match_id, None)
            self._pubsubs.pop(match_id, None)
            self._ready.pop(match_id, None)
            self._queues.pop(match_id, None)
            self._local_fallback.discard(match_id)
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def publish_event(self, match_id: str, payload: dict) -> None:
        message = serialize_event(payload)
        redis = await self._redis_client()
        if redis is not None and match_id not in self._local_fallback:
            try:
                await redis.publish(self._channel(match_id), message)
                return
            except Exception:
                logger.exception(
                    "Redis publish failed for match %s; using in-process fan-out", match_id
                )
                self._local_fallback.add(match_id)
        self._fanout_local(match_id, message)

    async def subscribe(
        self, match_id: str
    ) -> tuple[asyncio.Queue[str], Callable[[], Awaitable[None]]]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=QUEUE_MAXSIZE)
        # Register the queue *before* the Redis handshake so a frame published
        # while the listener is still subscribing is buffered, never dropped.
        async with self._lock:
            self._queues[match_id].add(queue)
        try:
            await self._ensure_redis_listener(match_id)
        except Exception:
            logger.exception("Redis listener setup failed for match %s", match_id)
            self._local_fallback.add(match_id)

        async def unsubscribe() -> None:
            async with self._lock:
                self._queues[match_id].discard(queue)
                self._closed.discard(queue)
            await self._stop_listener_if_idle(match_id)

        return queue, unsubscribe


pubsub_manager = PubSubManager()
