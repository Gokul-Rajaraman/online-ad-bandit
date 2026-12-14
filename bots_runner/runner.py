"""Bots that visit the live site through its public API, like a browser would.

Each bot is drawn from a scenario with `adbandit.bots`, the same model the offline simulator uses:
its own taste for each ad, a preference for the left slot, a click delay, and "not interested" for
the ad it likes least. The server never sees the scenario. It only sees requests, so the bandit has
to learn the ground truth from clicks, exactly as in the simulator.

Timing is real: an ad stays on screen for 15 s. `time_scale` shrinks every wait for tests (the
server's click windows stay 15 s, so a scaled bot is simply a fast reader).
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field

import httpx
import numpy as np

from adbandit.bots import Bot, new_bot
from adbandit.scenarios import Scenario

log = logging.getLogger("bots")

RATES = {"slow": 0.5, "fast": 2.0}  # new bots per second


@dataclass
class RunStats:
    sessions: int = 0
    pageviews: int = 0
    clicks: int = 0
    dismissals: int = 0
    errors: int = 0
    outcomes: dict = field(default_factory=dict)


class BotRunner:
    def __init__(
        self,
        api: str,
        bot_key: str,
        scenario: Scenario,
        arrival_rate: float,
        seed: int | None = None,
        time_scale: float = 1.0,
        max_bots: int = 400,
    ):
        self.api = api.rstrip("/")
        self.headers = {"X-Bot-Key": bot_key}
        self.scenario = scenario
        self.arrival_rate = arrival_rate
        self.rng = np.random.default_rng(seed)
        self.time_scale = time_scale
        self.max_bots = max_bots  # cap on bots online at once, to protect a small server
        self.stats = RunStats()
        self.started = 0.0

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds * self.time_scale)

    def elapsed(self) -> float:
        """Experiment time in scenario seconds since the run started (drives scheduled drifts)."""
        return (time.monotonic() - self.started) / self.time_scale

    async def run(self, until, should_continue=lambda: True) -> RunStats:
        """Send new bots until `until` (a monotonic time), then wait for the ones still browsing."""
        self.started = time.monotonic()
        limits = httpx.Limits(max_connections=50, max_keepalive_connections=50)
        async with httpx.AsyncClient(headers=self.headers, timeout=10.0, limits=limits) as client:
            tasks: set[asyncio.Task] = set()
            while time.monotonic() < until and should_continue():
                if len(tasks) < self.max_bots:
                    bot = new_bot(str(uuid.uuid4()), self.scenario, self.rng)
                    task = asyncio.create_task(self.visit(client, bot, until))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)
                await self.sleep(float(self.rng.exponential(1 / self.arrival_rate)))
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
        return self.stats

    async def visit(self, client: httpx.AsyncClient, bot: Bot, until: float) -> None:
        """One bot: a session, and maybe a return visit later."""
        while True:
            await self.session(client, bot, until)
            if self.rng.random() >= self.scenario.return_prob:
                return
            gap = float(self.rng.exponential(self.scenario.return_gap_mean))
            if time.monotonic() + gap * self.time_scale >= until:
                return
            await self.sleep(gap)

    async def session(self, client: httpx.AsyncClient, bot: Bot, until: float) -> None:
        self.stats.sessions += 1
        session_id = str(uuid.uuid4())
        pageviews = int(self.rng.geometric(1 / self.scenario.mean_pageviews))
        for _ in range(pageviews):
            if time.monotonic() >= until:
                return
            try:
                reactions = await self.pageview(client, bot, session_id)
                # The ads stay up for one rotation; the bot reacts to them during it.
                await asyncio.gather(self.sleep(self.scenario.rotation_seconds), reactions)
            except httpx.HTTPError as e:
                self.stats.errors += 1
                log.debug("bot %s: %s", bot.user_id, e)
                return  # a bot that hits an error leaves, like a person would

    async def pageview(self, client: httpx.AsyncClient, bot: Bot, session_id: str):
        """Ask for a pair of ads. Returns an awaitable for the bot's clicks and dismissals."""
        resp = await client.post(f"{self.api}/api/slots", json={"u": bot.user_id, "s": session_id})
        resp.raise_for_status()
        ads = resp.json()["ads"]
        self.stats.pageviews += 1
        ctrs = np.asarray(self.scenario.ctrs_at(self.elapsed()))
        arms = [ad["arm"] for ad in ads]
        positions = [ad["side"] for ad in ads]
        reactions = bot.react(arms, positions, ctrs, self.scenario, self.rng)
        return asyncio.gather(*(self.react(client, bot, ads[r.slot], r) for r in reactions))

    async def react(self, client, bot, ad, reaction) -> None:
        await self.sleep(reaction.delay)
        if reaction.kind == "click":
            resp = await client.get(ad["href"], follow_redirects=False)
            outcome = resp.headers.get("location", "").split("outcome=")[-1].split("&")[0]
            self.stats.clicks += 1
            self.stats.outcomes[outcome] = self.stats.outcomes.get(outcome, 0) + 1
        else:
            resp = await client.post(
                f"{self.api}/api/dismiss", json={"u": bot.user_id, "impression_id": ad["impression_id"]}
            )
            resp.raise_for_status()
            self.stats.dismissals += 1
