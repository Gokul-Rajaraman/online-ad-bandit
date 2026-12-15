"""Choosing ads for a request and recording what the visitor does with them.

The request path only reads the posterior. Clicks, dismissals and pauses go through the Lua scripts
in `store`, which change one impression atomically and push an event for the worker.
"""

from __future__ import annotations

import os
import threading
import uuid
from dataclasses import dataclass

import numpy as np
from django.conf import settings

from adbandit import ArmState, BetaPrior, make_policy
from ads import store
from ads.catalog import catalog

SIDES = ("left", "right")
PRIOR = BetaPrior()
POLICY = make_policy("thompson")


class NoActiveExperiment(Exception):
    pass


# One random generator per process and thread, seeded from the operating system. gunicorn forks its
# workers from one parent; checking the pid makes each child draw its own seed after the fork, so two
# processes never produce the same sequence of ads.
_local = threading.local()


def rng() -> np.random.Generator:
    if getattr(_local, "pid", None) != os.getpid():
        _local.rng = np.random.default_rng()
        _local.pid = os.getpid()
    return _local.rng


def read_state(exp: int, r=None) -> ArmState:
    """The experiment's posterior as an ArmState, read from Redis in one round trip."""
    r = r or store.client()
    pipe = r.pipeline(transaction=False)
    pipe.hgetall(store.arms_key(exp))
    pipe.hgetall(store.status_key(exp))
    counts, status = pipe.execute()
    return state_from_redis(len(catalog()), counts, status)


def state_from_redis(n_arms: int, counts: dict, status: dict) -> ArmState:
    state = ArmState(n_arms, PRIOR)
    for a in range(n_arms):
        s = int(counts.get(f"{a}:s", 0))
        f = int(counts.get(f"{a}:f", 0))
        state.successes[a] = s
        state.failures[a] = f
        state.clicks[a] = s
        state.impressions[a] = s + f
        state.served[a] = int(counts.get(f"{a}:n", 0))
        state.dismissals[a] = int(counts.get(f"{a}:d", 0))
        state.active[a] = status.get(str(a)) != "paused"
    return state


@dataclass(frozen=True)
class ServedAd:
    side: str
    impression_id: str
    arm: int
    label: str
    src: str
    photo: str


def pick_creative(creatives, avoid_photos, g: np.random.Generator):
    """One of the arm's creatives at random, skipping photos in `avoid_photos` when it can.

    The choice never depends on the posterior, and every photo of an arm is treated alike, so each
    photo stays equally likely on average and the arms are still compared fairly.
    """
    allowed = [c for c in creatives if c[2] not in avoid_photos] or list(creatives)
    return allowed[int(g.integers(len(allowed)))]


def serve(
    user: str, sides=SIDES, showing=None, session=None, is_bot=False, avoid_photos=()
) -> tuple[int, list[ServedAd]]:
    """Pick one ad per requested side from the active experiment and open their click windows.

    `showing` is the arm still on screen in the other slot, if any. It's avoided like a dismissed
    arm: used only if nothing else is left. `avoid_photos` are the photos on screen now (the ones
    being replaced and the one staying); the new ads use other photos, and never the same photo
    side by side.
    """
    r = store.client()
    exp = r.get(store.ACTIVE)
    if exp is None:
        raise NoActiveExperiment
    exp = int(exp)

    pipe = r.pipeline(transaction=False)
    pipe.hgetall(store.arms_key(exp))
    pipe.hgetall(store.status_key(exp))
    pipe.smembers(store.dismissed_key(exp, user))
    counts, status, dismissed = pipe.execute()

    arms = catalog()
    state = state_from_redis(len(arms), counts, status)
    avoid = {int(a) for a in dismissed}
    if showing is not None:
        avoid.add(int(showing))

    g = rng()
    picks, draws = POLICY.select_with_draws(state, len(sides), g, exclude=avoid)
    positions = list(sides)
    if len(positions) == 2:
        g.shuffle(positions)  # random left/right: position bias averages out over arms

    t = store.now()
    deadline = t + settings.CLICK_WINDOW_SECONDS
    served = []
    photos_used = set(avoid_photos)
    pipe = r.pipeline(transaction=True)
    for arm, side in zip(picks, positions):
        imp_id = str(uuid.uuid4())
        creative_id, path, photo = pick_creative(arms[arm].creatives, photos_used, g)
        photos_used.add(photo)
        theta = float(draws[arm])  # the posterior draw that won this slot
        fields = {
            "experiment": exp,
            "user": user,
            "arm": arm,
            "creative": creative_id,
            "position": side,
            "served_at": repr(t),
            "deadline": repr(deadline),
        }
        pipe.hset(store.imp_key(imp_id), mapping=fields)
        pipe.expire(store.imp_key(imp_id), settings.IMPRESSION_TTL_SECONDS)
        pipe.zadd(store.PENDING, {imp_id: deadline})
        pipe.xadd(
            store.EVENTS,
            {
                "type": "impression",
                "imp": imp_id,
                **fields,
                "session": session or "",
                "bot": int(is_bot),
                "theta": repr(theta),
                "policy": POLICY.name,
            },
        )
        served.append(ServedAd(side, imp_id, arm, arms[arm].label, path, photo))
    pipe.execute()
    served.sort(key=lambda ad: SIDES.index(ad.side))
    return exp, served


def record_latency(ms: float) -> None:
    """Keep the last 1,000 /api/slots durations for the stats page's health panel."""
    pipe = store.client().pipeline(transaction=False)
    pipe.lpush(store.SLOTS_MS, round(ms, 2))
    pipe.ltrim(store.SLOTS_MS, 0, 999)
    pipe.execute()


def click(user: str, imp_id: str) -> tuple[str, int | None]:
    """Record a click. Returns (outcome, arm): counted, late, duplicate or unknown."""
    keys = [store.imp_key(imp_id), store.EVENTS]
    outcome, arm = store.script("click")(keys=keys, args=[user, repr(store.now()), imp_id])
    return outcome, (int(arm) if arm != "" else None)


def dismiss(user: str, imp_id: str) -> str:
    keys = [store.imp_key(imp_id), store.EVENTS, store.PENDING, store.PAUSED]
    args = [user, repr(store.now()), imp_id, settings.DISMISSED_TTL_SECONDS]
    return store.script("dismiss")(keys=keys, args=args)


def pause(user: str, imp_ids: list[str]) -> int:
    args = [user, repr(store.now()), settings.IMPRESSION_TTL_SECONDS, *imp_ids]
    return int(store.script("pause")(keys=[store.PENDING, store.PAUSED], args=args))


def resume(user: str, imp_ids: list[str]) -> int:
    args = [user, repr(store.now()), settings.IMPRESSION_TTL_SECONDS, *imp_ids]
    return int(store.script("resume")(keys=[store.PENDING, store.PAUSED], args=args))


def leave(user: str, imp_ids: list[str]) -> int:
    args = [user, repr(store.now()), *imp_ids]
    return int(store.script("leave")(keys=[store.PENDING, store.PAUSED], args=args))
