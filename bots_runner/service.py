"""Bots on demand. The runner waits until an admin starts bots from the stats page.

The API writes a run request to the Redis hash `bots:run` (experiment, scenario, rate, until). This
loop checks it every couple of seconds. Bots run for the active experiment until `until`, and stop
early if the request is cancelled or another experiment becomes active. The rest of the time the
runner just sleeps, so the free server stays idle.
"""

from __future__ import annotations

import asyncio
import logging
import time

import redis.asyncio as redis

from adbandit.scenarios import load_scenario
from bots_runner.runner import RATES, BotRunner

log = logging.getLogger("bots")
RUN_KEY = "bots:run"
ACTIVE = "active_experiment"


async def _wanted(r, cfg: dict) -> bool:
    current = await r.hgetall(RUN_KEY)
    return (
        current.get("experiment") == cfg["experiment"]
        and current.get("until") == cfg["until"]
        and float(cfg["until"]) > time.time()
        and await r.get(ACTIVE) == cfg["experiment"]
    )


async def serve_forever(api: str, bot_key: str, redis_url: str, poll: float = 2.0) -> None:
    r = redis.from_url(redis_url, decode_responses=True)
    log.info("bot runner waiting for requests")
    while True:
        cfg = await r.hgetall(RUN_KEY)
        if not cfg or not await _wanted(r, cfg):
            await asyncio.sleep(poll)
            continue

        state = {"go": True}

        async def watch():
            while state["go"]:
                await asyncio.sleep(poll)
                state["go"] = await _wanted(r, cfg)

        watcher = asyncio.create_task(watch())
        runner = BotRunner(api, bot_key, load_scenario(cfg["scenario"]), RATES.get(cfg["rate"], RATES["slow"]))
        until = time.monotonic() + max(0.0, float(cfg["until"]) - time.time())
        log.info("bots on: experiment %s, %s, %s", cfg["experiment"], cfg["scenario"], cfg["rate"])
        stats = await runner.run(until, should_continue=lambda: state["go"])
        state["go"] = False
        watcher.cancel()
        log.info("bots off: %s", stats)
        # Clear the request if it's still the one we ran, so the stats page shows bots as off.
        if (await r.hgetall(RUN_KEY)).get("until") == cfg["until"]:
            await r.delete(RUN_KEY)
