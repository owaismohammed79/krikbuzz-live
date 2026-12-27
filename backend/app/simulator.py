"""Always-live demo simulator: `python -m app.simulator`."""

from __future__ import annotations

import asyncio
import logging
import time

from app.config import settings
from app.db import AsyncSessionLocal, close_redis, init_db
from app.services.match_ops import record_delivery

logger = logging.getLogger("krikbuzz.simulator")

DEMO_MATCH_ID = "demo"


async def run_simulator(*, manage_resources: bool = True) -> None:
    """Drive the demo match.

    ``manage_resources=True`` (the CLI default) owns ``init_db()`` and
    ``close_redis()``. The API lifespan passes ``False`` when the simulator
    runs in-process so Redis is not closed twice on shutdown.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if manage_resources:
        await init_db()
    interval = float(settings.SIMULATOR_INTERVAL_SEC)
    next_deadline = time.monotonic()
    logger.info("Simulator started for match '%s' every %.2fs", DEMO_MATCH_ID, interval)

    try:
        while True:
            started = time.monotonic()
            try:
                async with AsyncSessionLocal() as db:
                    payload = await record_delivery(db, DEMO_MATCH_ID)
                logger.info(
                    "seq=%s innings=%s over=%s.%s score=%s/%s",
                    payload.get("seq"),
                    payload.get("innings"),
                    payload.get("over_num"),
                    payload.get("ball_in_over"),
                    (payload.get("scoreboard") or {}).get("runs"),
                    (payload.get("scoreboard") or {}).get("wickets"),
                )
            except Exception:
                logger.exception("Failed to emit delivery; retrying on next tick")

            next_deadline += interval
            now = time.monotonic()
            delay = next_deadline - now
            elapsed = now - started
            if elapsed >= 3.0:
                logger.warning("Delivery cycle took %.3fs (limit 3.0s)", elapsed)
            if delay > 0:
                await asyncio.sleep(delay)
            else:
                next_deadline = now
    finally:
        if manage_resources:
            await close_redis()


def main() -> None:
    asyncio.run(run_simulator())


if __name__ == "__main__":
    main()
