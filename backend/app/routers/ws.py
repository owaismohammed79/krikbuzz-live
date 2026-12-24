"""Gap-free WebSocket reconnect replay and live match fan-out.

Flow (spec §5):
1. Subscribe first — register a bounded queue on ``match:{matchId}`` in
   buffering mode *before* touching Postgres, so nothing published during the
   replay window is lost.
2. DB replay — ``balls WHERE match_id = :id AND seq > :since ORDER BY seq ASC``
   flushed as ``type: "ball"`` frames while tracking ``last_sent_seq``.
3. Drain & deduplicate — buffered frames are replayed after the DB replay;
   ``ball`` frames with ``seq <= last_sent_seq`` are dropped and any gap
   (``seq > last_sent_seq + 1``) is back-filled from Postgres first.
4. Slow-client protection — every frame is pre-serialized once by the publisher
   and each socket write is bounded by ``SEND_TIMEOUT_SECONDS`` so one stalled
   client can never block fan-out to the others.
"""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.websockets import WebSocketState

from app.db import AsyncSessionLocal
from app.models import Ball, Game, Match
from app.services.cricket_engine import (
    innings_complete,
    serialize_ball,
)
from app.services.match_ops import match_view
from app.services.predictions import get_leaderboard_entries
from app.services.pubsub import CLOSE_SENTINEL, pubsub_manager, serialize_event

logger = logging.getLogger(__name__)

router = APIRouter()
SEND_TIMEOUT_SECONDS = 2.0


async def _send_text(websocket: WebSocket, message: str) -> None:
    await asyncio.wait_for(websocket.send_text(message), timeout=SEND_TIMEOUT_SECONDS)


async def _game_balls_upto(db: AsyncSession, game_id: int, seq: int) -> list[Ball]:
    result = await db.execute(
        select(Ball)
        .where(Ball.game_id == game_id, Ball.seq <= seq)
        .order_by(Ball.seq.asc())
    )
    return list(result.scalars().all())


def _ball_frame(
    match: Match,
    game: Optional[Game],
    game_balls: list[Ball],
    ball: Ball,
) -> dict[str, Any]:
    """Build a ``type: "ball"`` frame from an already-loaded game prefix."""
    innings = int(ball.innings or 1)
    innings1_total = sum(
        int(b.runs_off_bat or 0) + int(b.extras or 0) for b in game_balls if b.innings == 1
    )
    # The persisted game may have ended since this ball was played.
    ended = innings_complete(
        game_balls, innings, match.overs_limit, innings1_total if innings == 2 else None
    )
    current_innings = 2 if ended else innings
    game_status = "completed" if innings == 2 and ended else "live"
    payload: dict[str, Any] = {
        "type": "ball",
        "matchId": match.id,
        **serialize_ball(ball),
        **match_view(match, game_balls, current_innings, game_status),
    }
    if game_status == "completed" and game is not None and game.result_text:
        payload["result_text"] = game.result_text
    return payload


async def _build_frames(
    db: AsyncSession,
    match: Match,
    balls: list[Ball],
) -> list[dict[str, Any]]:
    """Build ball frames with one game-prefix query per game (not per ball)."""
    if not balls:
        return []

    grouped: dict[int, list[Ball]] = {}
    for ball in balls:
        grouped.setdefault(int(ball.game_id), []).append(ball)

    frames: list[dict[str, Any]] = []
    for game_id, wanted in grouped.items():
        game = await db.get(Game, game_id)
        wanted_seqs = {int(ball.seq) for ball in wanted}
        history = await _game_balls_upto(db, game_id, max(wanted_seqs))
        prefix: list[Ball] = []
        for ball in history:
            prefix.append(ball)
            if int(ball.seq) in wanted_seqs:
                frames.append(_ball_frame(match, game, prefix, ball))

    frames.sort(key=lambda frame: int(frame["seq"]))
    return frames


async def _send_frame(websocket: WebSocket, frame: dict[str, Any]) -> None:
    await _send_text(websocket, serialize_event(frame))


async def _replay(
    websocket: WebSocket,
    match_id: str,
    since: int,
    through: int | None = None,
) -> int:
    """Release the connection before waiting on a fan, even during replay."""
    async with AsyncSessionLocal() as db:
        match = await db.get(Match, match_id)
        if match is None:
            raise WebSocketDisconnect(code=1008)
        query = select(Ball).where(Ball.match_id == match_id, Ball.seq > since)
        if through is not None:
            query = query.where(Ball.seq <= through)
        balls = await db.scalars(query.order_by(Ball.seq))
        frames = await _build_frames(db, match, list(balls))

    for frame in frames:
        await _send_frame(websocket, frame)
        since = frame["seq"]
    return since


async def _forward_live_event(
    websocket: WebSocket,
    match_id: str,
    raw: str,
    last_sent_seq: int,
) -> int:
    if raw == CLOSE_SENTINEL:
        raise WebSocketDisconnect(code=1008)
    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return last_sent_seq
    if not isinstance(event, dict):
        return last_sent_seq

    if event.get("type") == "ball":
        seq = event.get("seq")
        if type(seq) is not int or seq <= last_sent_seq:
            return last_sent_seq
        if seq != last_sent_seq + 1 or "scoreboard" not in event or "prediction_window" not in event:
            # Publishers commit before broadcasting. Recover the entire range
            # including this delivery, and advance only to a persisted ball.
            return await _replay(websocket, match_id, last_sent_seq, seq)
        await _send_text(websocket, raw)
        return seq

    if event.get("type") == "leaderboard" and "leaderboard" not in event:
        async with AsyncSessionLocal() as db:
            event["leaderboard"] = await get_leaderboard_entries(db, match_id)
        await _send_frame(websocket, event)
    else:
        await _send_text(websocket, raw)
    return last_sent_seq


async def _stream(websocket: WebSocket, match_id: str, since: int) -> None:
    # One FIFO buffers during replay and carries live events thereafter.
    queue, unsubscribe = await pubsub_manager.subscribe(match_id)
    try:
        seq = await _replay(websocket, match_id, since)
        while True:
            seq = await _forward_live_event(websocket, match_id, await queue.get(), seq)
    finally:
        await unsubscribe()


async def _wait_for_disconnect(websocket: WebSocket) -> None:
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass


@router.websocket("/ws")
async def match_websocket(
    websocket: WebSocket,
    matchId: str = Query("demo"),
    since: int = Query(0, ge=0),
) -> None:
    await websocket.accept()
    tasks = (
        asyncio.create_task(_stream(websocket, matchId, since)),
        asyncio.create_task(_wait_for_disconnect(websocket)),
    )
    try:
        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    except Exception:
        logger.exception("WebSocket session failed for match %s", matchId)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        if websocket.client_state == WebSocketState.CONNECTED:
            try:
                await websocket.close()
            except (WebSocketDisconnect, RuntimeError):
                pass
