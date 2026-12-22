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
    compute_prediction_window,
    compute_scoreboard,
    serialize_ball,
)
from app.services.predictions import get_leaderboard_entries
from app.services.pubsub import CLOSE_SENTINEL, pubsub_manager, serialize_event

logger = logging.getLogger(__name__)

router = APIRouter()
SEND_TIMEOUT_SECONDS = 2.0


async def _send_text(websocket: WebSocket, message: str) -> None:
    await asyncio.wait_for(websocket.send_text(message), timeout=SEND_TIMEOUT_SECONDS)


async def _load_match_balls(db: AsyncSession, match_id: str, since: int) -> list[Ball]:
    result = await db.execute(
        select(Ball)
        .where(Ball.match_id == match_id, Ball.seq > since)
        .order_by(Ball.seq.asc())
    )
    return list(result.scalars().all())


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
    current_innings = int(game.current_innings) if game is not None else innings
    game_status = game.status if game is not None else "live"
    scoreboard = compute_scoreboard(
        game_balls,
        innings,
        match.team_a,
        match.team_b,
        match.overs_limit,
        ball.game_id,
        ball.seq,
        innings1_total=innings1_total if innings == 2 else None,
    )
    prediction_window = compute_prediction_window(
        game_balls,
        ball.game_id,
        current_innings,
        match.overs_limit,
        game_status,
    )
    payload: dict[str, Any] = {
        "type": "ball",
        "matchId": match.id,
        **serialize_ball(ball),
        "scoreboard": scoreboard,
        "prediction_window": prediction_window,
    }
    if game is not None and game.status == "completed" and game.result_text:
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


async def _send_ball(websocket: WebSocket, db: AsyncSession, match: Match, ball: Ball) -> None:
    game = await db.get(Game, ball.game_id)
    game_balls = await _game_balls_upto(db, ball.game_id, ball.seq)
    await _send_frame(websocket, _ball_frame(match, game, game_balls, ball))


async def _replay_from_db(
    websocket: WebSocket,
    db: AsyncSession,
    match: Match,
    since: int,
) -> int:
    """Step 2: flush ``seq > since`` ordered ``seq ASC`` and return last sent seq."""
    last_sent_seq = since
    balls = await _load_match_balls(db, match.id, since)
    for frame in await _build_frames(db, match, balls):
        await _send_frame(websocket, frame)
        last_sent_seq = int(frame["seq"])
    return last_sent_seq


async def _fill_gap(
    websocket: WebSocket,
    db: AsyncSession,
    match: Match,
    last_sent_seq: int,
    next_seq: int,
) -> int:
    """Recover a missed ``seq`` range from Postgres before continuing."""
    if next_seq <= last_sent_seq + 1:
        return last_sent_seq
    missing = [
        ball
        for ball in await _load_match_balls(db, match.id, last_sent_seq)
        if int(ball.seq) < next_seq
    ]
    for frame in await _build_frames(db, match, missing):
        await _send_frame(websocket, frame)
        last_sent_seq = max(last_sent_seq, int(frame["seq"]))
    return last_sent_seq


async def _forward_live_event(
    websocket: WebSocket,
    db: AsyncSession,
    match: Match,
    raw: str,
    last_sent_seq: int,
) -> int:
    """Step 3: deduplicate, gap-fill and forward one buffered frame."""
    if raw == CLOSE_SENTINEL:
        raise WebSocketDisconnect(code=1008)

    try:
        event = json.loads(raw)
    except json.JSONDecodeError:
        return last_sent_seq
    if not isinstance(event, dict):
        return last_sent_seq

    if event.get("type") == "ball":
        try:
            seq = int(event.get("seq") or 0)
        except (TypeError, ValueError):
            return last_sent_seq
        if seq <= last_sent_seq:
            # Duplicate already covered by the DB replay: discard.
            return last_sent_seq
        last_sent_seq = await _fill_gap(websocket, db, match, last_sent_seq, seq)
        if seq <= last_sent_seq:
            return last_sent_seq
        if "scoreboard" not in event or "prediction_window" not in event:
            ball = await db.scalar(
                select(Ball).where(Ball.match_id == match.id, Ball.seq == seq)
            )
            if ball is not None:
                await _send_ball(websocket, db, match, ball)
                return seq
            # Not (yet) persisted: never let it advance last_sent_seq.
            return last_sent_seq
        await _send_text(websocket, raw)
        return seq

    # Non-ball events (commentary / chat / leaderboard) never move last_sent_seq.
    if event.get("type") == "leaderboard" and "leaderboard" not in event:
        event = dict(event)
        event["leaderboard"] = await get_leaderboard_entries(db, match.id)
        await _send_frame(websocket, event)
        return last_sent_seq

    await _send_text(websocket, raw)
    return last_sent_seq


def _drain_nowait(queue: asyncio.Queue[str]) -> list[str]:
    frames: list[str] = []
    while True:
        try:
            frames.append(queue.get_nowait())
        except asyncio.QueueEmpty:
            break
    return frames


async def _close_quietly(websocket: WebSocket) -> None:
    if websocket.client_state == WebSocketState.CONNECTED:
        try:
            await websocket.close()
        except Exception:
            pass


@router.websocket("/ws")
async def match_websocket(
    websocket: WebSocket,
    matchId: str = Query("demo"),
    since: int = Query(0),
) -> None:
    await websocket.accept()
    queue: Optional[asyncio.Queue[str]] = None
    unsubscribe = None
    getter: Optional[asyncio.Task[str]] = None
    try:
        # Step 1: subscribe (buffering mode) before any Postgres query.
        queue, unsubscribe = await pubsub_manager.subscribe(matchId)

        async with AsyncSessionLocal() as db:
            match = await db.get(Match, matchId)
            if match is None:
                await _close_quietly(websocket)
                return

            # Step 2: DB replay.
            last_sent_seq = await _replay_from_db(
                websocket, db, match, int(since or 0)
            )

            # Step 3: drain frames buffered during the replay, deduplicated.
            for raw in _drain_nowait(queue):
                last_sent_seq = await _forward_live_event(
                    websocket, db, match, raw, last_sent_seq
                )

            # Steady state: interleave queue reads with disconnect detection.
            # The pending ``queue.get()`` is kept across iterations so a frame
            # can never be dequeued and then dropped by a cancellation.
            while True:
                if getter is None:
                    getter = asyncio.create_task(queue.get())
                receiver = asyncio.create_task(websocket.receive())
                done, pending = await asyncio.wait(
                    {getter, receiver},
                    return_when=asyncio.FIRST_COMPLETED,
                )

                if receiver in pending:
                    receiver.cancel()
                    try:
                        await receiver
                    except (asyncio.CancelledError, Exception):
                        pass

                if getter in done:
                    raw = getter.result()
                    getter = None
                    last_sent_seq = await _forward_live_event(
                        websocket, db, match, raw, last_sent_seq
                    )
                    for buffered in _drain_nowait(queue):
                        last_sent_seq = await _forward_live_event(
                            websocket, db, match, buffered, last_sent_seq
                        )

                if receiver in done:
                    message = receiver.result()
                    if message.get("type") == "websocket.disconnect":
                        break
    except (WebSocketDisconnect, asyncio.TimeoutError, asyncio.CancelledError):
        pass
    except Exception:
        logger.exception("WebSocket session failed for match %s", matchId)
    finally:
        if getter is not None:
            getter.cancel()
            try:
                await getter
            except (asyncio.CancelledError, Exception):
                pass
        if unsubscribe is not None:
            try:
                await unsubscribe()
            except Exception:
                pass
        await _close_quietly(websocket)
