"""Realtime tests: 50-client fan-out under 1s and gap-free reconnect replay.

These tests boot a real ``uvicorn`` server on an ephemeral free localhost port
inside the pytest event loop.  The server process shares the very same
``app`` object, in-memory SQLite engine (``StaticPool``) and in-process
pub/sub hub as the test, so balls emitted over HTTP are fanned out to every
WebSocket client through the production code path (``app/routers/ws.py``).
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest
import pytest_asyncio
import uvicorn
import websockets
from httpx import AsyncClient
from websockets.asyncio.client import ClientConnection

from app.main import app

FAN_OUT_DEADLINE_SECONDS = 1.0
CLIENT_COUNT = 50


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest_asyncio.fixture
async def live_server(db: None) -> AsyncIterator[dict[str, Any]]:
    """Real uvicorn server on an ephemeral port, sharing the test app/DB."""
    port = _free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        # The DB/schema is already created by the ``db`` fixture; re-running
        # the app lifespan would only re-seed an already-seeded database.
        lifespan="off",
        ws_ping_interval=None,
        ws_ping_timeout=None,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve(), name=f"uvicorn:{port}")

    deadline = time.monotonic() + 10.0
    while not server.started:
        if task.done():  # pragma: no cover - server failed to boot
            task.result()
            raise RuntimeError("uvicorn server exited before starting")
        if time.monotonic() > deadline:  # pragma: no cover
            raise TimeoutError("uvicorn server did not start within 10s")
        await asyncio.sleep(0.01)

    try:
        yield {"port": port, "base_url": f"ws://127.0.0.1:{port}/ws"}
    finally:
        server.should_exit = True
        try:
            await asyncio.wait_for(task, timeout=10.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):  # pragma: no cover
            task.cancel()


def _ws_url(live_server: dict[str, Any], match_id: str = "demo", since: int = 0) -> str:
    return f"{live_server['base_url']}?matchId={match_id}&since={since}"


async def _connect(url: str) -> ClientConnection:
    return await websockets.connect(url, open_timeout=10, close_timeout=5, max_queue=256)


async def _recv_json(
    ws: ClientConnection, timeout: float = 5.0, *, want: str | None = None
) -> dict[str, Any]:
    """Receive frames until one of ``want`` type arrives (skipping others)."""
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError(f"no '{want}' frame within {timeout}s")
        raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            continue
        if want is None or payload.get("type") == want:
            return payload


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _simulate(
    async_client: AsyncClient, admin_token: str, *, runs_off_bat: int = 1
) -> dict[str, Any]:
    response = await async_client.post(
        "/api/matches/demo/simulate",
        headers=_auth(admin_token),
        json={
            "runs_off_bat": runs_off_bat,
            "extra_type": "none",
            "extras": 0,
            "is_legal": True,
            "is_wicket": False,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


# ---------------------------------------------------------------------------
# 50 concurrent WebSocket clients
# ---------------------------------------------------------------------------
async def test_fifty_concurrent_clients_receive_every_ball_within_one_second(
    live_server: dict[str, Any],
    async_client: AsyncClient,
    admin_token: str,
) -> None:
    url = _ws_url(live_server)
    connections: list[ClientConnection] = []
    try:
        connections = await asyncio.gather(*(_connect(url) for _ in range(CLIENT_COUNT)))
        assert len(connections) == CLIENT_COUNT

        ball_count = 5
        latencies: list[float] = []
        expected_seq = 0

        for _ in range(ball_count):
            started = time.perf_counter()
            payload = await _simulate(async_client, admin_token, runs_off_bat=1)
            expected_seq = payload["seq"]

            frames = await asyncio.gather(
                *(_recv_json(ws, FAN_OUT_DEADLINE_SECONDS * 3, want="ball") for ws in connections)
            )
            elapsed = time.perf_counter() - started
            latencies.append(elapsed)

            # Every one of the 50 clients saw this ball, within the deadline.
            assert elapsed < FAN_OUT_DEADLINE_SECONDS, (
                f"ball seq={expected_seq} fanned out in {elapsed:.3f}s "
                f"(>= {FAN_OUT_DEADLINE_SECONDS}s)"
            )

            seqs = [frame["seq"] for frame in frames]
            assert len(seqs) == CLIENT_COUNT
            assert set(seqs) == {expected_seq}, "clients received divergent seq values"

            for frame in frames:
                assert frame["type"] == "ball"
                assert frame["matchId"] == "demo"
                assert frame["scoreboard"]["runs"] >= 1
                assert "prediction_window" in frame

        assert latencies and max(latencies) < FAN_OUT_DEADLINE_SECONDS
    finally:
        await asyncio.gather(
            *(ws.close() for ws in connections), return_exceptions=True
        )


async def test_fifty_clients_see_strictly_increasing_seq_with_no_duplicates(
    live_server: dict[str, Any],
    async_client: AsyncClient,
    admin_token: str,
) -> None:
    url = _ws_url(live_server)
    connections: list[ClientConnection] = []
    ball_count = 4
    try:
        connections = await asyncio.gather(*(_connect(url) for _ in range(CLIENT_COUNT)))

        # Emit every ball first, then drain: this proves nothing is dropped even
        # when frames arrive faster than clients read them.
        expected: list[int] = []
        for _ in range(ball_count):
            payload = await _simulate(async_client, admin_token, runs_off_bat=1)
            expected.append(payload["seq"])

        async def collect(ws: ClientConnection) -> list[int]:
            seen: list[int] = []
            deadline = time.monotonic() + 10.0
            while len(seen) < ball_count:
                remaining = deadline - time.monotonic()
                assert remaining > 0, f"client only got {seen} of {expected}"
                frame = await _recv_json(ws, remaining, want="ball")
                seen.append(frame["seq"])
            return seen

        started = time.perf_counter()
        received = await asyncio.gather(*(collect(ws) for ws in connections))
        elapsed = time.perf_counter() - started

        assert len(received) == CLIENT_COUNT
        for seqs in received:
            assert seqs == expected, f"gap/duplicate: {seqs} != {expected}"
            assert seqs == sorted(set(seqs)), "seq must be strictly increasing"
        assert elapsed < FAN_OUT_DEADLINE_SECONDS, f"drain took {elapsed:.3f}s"
    finally:
        await asyncio.gather(
            *(ws.close() for ws in connections), return_exceptions=True
        )


# ---------------------------------------------------------------------------
# Disconnect / reconnect replay
# ---------------------------------------------------------------------------
async def test_disconnect_reconnect_replays_exact_missed_range_then_goes_live(
    live_server: dict[str, Any],
    async_client: AsyncClient,
    admin_token: str,
) -> None:
    ws = await _connect(_ws_url(live_server, since=0))
    try:
        # Three live balls while connected.
        for _ in range(3):
            payload = await _simulate(async_client, admin_token, runs_off_bat=1)
            frame = await _recv_json(ws, 5.0, want="ball")
            assert frame["seq"] == payload["seq"]
        disconnect_seq = 3
    finally:
        await ws.close()

    # Five balls are emitted while the fan is offline.
    missed: list[int] = []
    for _ in range(5):
        payload = await _simulate(async_client, admin_token, runs_off_bat=2)
        missed.append(payload["seq"])
    assert missed == [disconnect_seq + 1 + i for i in range(5)]

    # Reconnect from the last seq the client actually saw.
    resumed = await _connect(_ws_url(live_server, since=disconnect_seq))
    try:
        replayed: list[int] = []
        for _ in range(5):
            frame = await _recv_json(resumed, 5.0, want="ball")
            replayed.append(frame["seq"])

        assert replayed == missed, f"replay must be exact and ordered, got {replayed}"

        # The socket is now live: the next ball arrives immediately after replay.
        live = await _simulate(async_client, admin_token, runs_off_bat=3)
        live_frame = await _recv_json(resumed, 5.0, want="ball")
        assert live_frame["seq"] == live["seq"] == missed[-1] + 1
        assert live_frame["runs_off_bat"] == 3
    finally:
        await resumed.close()


async def test_reconnect_with_no_missed_balls_does_not_duplicate(
    live_server: dict[str, Any],
    async_client: AsyncClient,
    admin_token: str,
) -> None:
    first = await _simulate(async_client, admin_token, runs_off_bat=4)
    assert first["seq"] == 1

    ws = await _connect(_ws_url(live_server, since=first["seq"]))
    try:
        # No replay frames are due; the very first frame must be the next ball.
        next_ball = await _simulate(async_client, admin_token, runs_off_bat=6)
        frame = await _recv_json(ws, 5.0, want="ball")

        assert frame["seq"] == next_ball["seq"] == 2
        assert frame["runs_off_bat"] == 6
    finally:
        await ws.close()


async def test_replay_from_zero_reconstructs_full_history(
    live_server: dict[str, Any],
    async_client: AsyncClient,
    admin_token: str,
) -> None:
    emitted: list[int] = []
    for _ in range(6):
        payload = await _simulate(async_client, admin_token, runs_off_bat=1)
        emitted.append(payload["seq"])

    ws = await _connect(_ws_url(live_server, since=0))
    try:
        replayed = [
            (await _recv_json(ws, 5.0, want="ball"))["seq"] for _ in range(len(emitted))
        ]
        assert replayed == emitted
    finally:
        await ws.close()


async def test_websocket_rejects_unknown_match(live_server: dict[str, Any]) -> None:
    ws = await _connect(_ws_url(live_server, match_id="ghost", since=0))
    try:
        # The handler closes the socket without sending anything.
        with pytest.raises(websockets.exceptions.ConnectionClosed):
            await asyncio.wait_for(ws.recv(), timeout=5.0)
    finally:
        await ws.close()
