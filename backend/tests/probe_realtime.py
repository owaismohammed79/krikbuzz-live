"""Run from backend with python -m tests.probe_realtime.

Supply PROBE_DATABASE_URL (postgresql://...@127.0.0.1:PORT/krik_probe)
and PROBE_REDIS_URL (redis://127.0.0.1:PORT/0) for disposable, empty
services. Uses port 28100 for a local API. Leaves test data for inspection.
"""

import asyncio
import json
import os
import sys
import time
from urllib.parse import urlsplit

import asyncpg
import httpx
import websockets
from redis.asyncio import Redis


async def receive_ball(socket):
    async with asyncio.timeout(1):
        while True:
            frame = json.loads(await socket.recv())
            if frame["type"] == "ball":
                return frame["seq"]


async def probe(pg, redis):
    from app.db import AsyncSessionLocal, close_redis, engine
    from app.services.match_ops import record_delivery

    async def connect(since):
        url = f"ws://127.0.0.1:28100/ws?matchId=demo&since={since}"
        return await websockets.connect(url, close_timeout=1, proxy=None)

    async def idle_transactions():
        return await pg.fetchval(
            "SELECT count(*) FROM pg_stat_activity "
            "WHERE datname = current_database() AND state = 'idle in transaction'"
        )

    clients = []
    server = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
        "--port", "28100", "--log-level", "warning", "--timeout-graceful-shutdown", "2",
    )
    try:
        async with httpx.AsyncClient(base_url="http://127.0.0.1:28100", trust_env=False) as http:
            async with asyncio.timeout(10):
                while server.returncode is None:
                    try:
                        (await http.get("/api/health")).raise_for_status()
                        break
                    except httpx.ConnectError:
                        await asyncio.sleep(0.1)
                else:
                    raise RuntimeError("API failed to start")

            clients = await asyncio.gather(*(connect(0) for _ in range(50)))
            await asyncio.sleep(0.5)
            assert await redis.pubsub_numsub("match:demo") == [("match:demo", 1)]
            print("Idle transactions before first ball", await idle_transactions())
            (await http.get("/api/matches", timeout=1)).raise_for_status()

        for seq in range(1, 10):
            if seq == 6:
                await clients.pop().close()
            if seq == 9:
                resumed = await connect(5)
                clients.append(resumed)
                replay = [await receive_ball(resumed) for _ in range(3)]
                print("Replayed", replay)
                assert replay == [6, 7, 8]

            start = time.perf_counter()
            async with AsyncSessionLocal() as db:
                await record_delivery(db, "demo", {
                    "runs_off_bat": 1, "is_wicket": False, "extra_type": "none", "extras": 0,
                })
            seen = await asyncio.gather(*(receive_ball(ws) for ws in clients))
            elapsed = time.perf_counter() - start
            print(f"Ball {seq}: {seen.count(seq)}/{len(clients)} in {elapsed * 1000:.1f} ms")
            assert seen == [seq] * len(clients) and elapsed < 1
        await asyncio.sleep(0.2)
        idle = await idle_transactions()
        print("Idle transactions after final ball", idle)
        assert idle == 0
    finally:
        await asyncio.gather(*(ws.close() for ws in clients), return_exceptions=True)
        if server.returncode is None:
            server.terminate()
        await server.wait()
        await engine.dispose()
        await close_redis()


async def main():
    database = os.environ["PROBE_DATABASE_URL"]
    cache = os.environ["PROBE_REDIS_URL"]
    for url, scheme, path in ((database, "postgresql", "/krik_probe"), (cache, "redis", "/0")):
        parts = urlsplit(url)
        if (parts.scheme, parts.hostname, parts.path) != (scheme, "127.0.0.1", path) or parts.query:
            raise SystemExit("Use dedicated loopback services as described in this script.")
    os.environ.update(
        DATABASE_URL=database.replace("postgresql://", "postgresql+asyncpg://", 1),
        REDIS_URL=cache, GEMINI_API_KEY="", GROQ_API_KEY="", OPENROUTER_API_KEY="",
    )
    pg = await asyncpg.connect(database)
    try:
        async with Redis.from_url(cache, decode_responses=True) as redis:
            if (await pg.fetchval("SELECT count(*) FROM pg_stat_user_tables")
                    or await redis.dbsize() or await redis.pubsub_channels()):
                raise SystemExit("Refusing to seed nonempty services")
            await probe(pg, redis)
    finally:
        await pg.close()


if __name__ == "__main__":
    asyncio.run(main())
