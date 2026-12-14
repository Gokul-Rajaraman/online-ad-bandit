"""Numbers for the stats page, computed from the live posterior.

This is the Phase 3 version: one JSON summary per experiment. Phase 6 adds the Plotly figures.
The result is cached in Redis for two seconds, so many people watching costs the same as one.
"""

from __future__ import annotations

import json

import numpy as np
from django.conf import settings

from adbandit import StoppingRule
from ads import store
from ads.catalog import catalog
from ads.serving import read_state

STOPPING = StoppingRule()


def summary(exp: int) -> dict:
    r = store.client()
    cached = r.get(store.stats_key(exp))
    if cached:
        return json.loads(cached)
    data = _compute(exp)
    r.set(store.stats_key(exp), json.dumps(data), ex=settings.STATS_CACHE_SECONDS)
    return data


def _compute(exp: int) -> dict:
    r = store.client()
    state = read_state(exp, r)
    rng = np.random.default_rng()
    stop = STOPPING.evaluate(state, rng)  # also gives P(best) and value remaining
    lo, hi = state.credible_interval()
    mean = state.mean()
    arms = []
    for a in catalog():
        i = a.id
        n = int(state.impressions[i])
        arms.append(
            {
                "arm": i,
                "label": a.label,
                "short_label": a.short_label,
                "status": "active" if state.active[i] else "paused",
                "impressions": n,
                "clicks": int(state.clicks[i]),
                "dismissals": int(state.dismissals[i]),
                "ctr": state.clicks[i] / n if n else None,
                "posterior_mean": float(mean[i]),
                "ci95": [float(lo[i]), float(hi[i])],
                "alpha": float(state.alpha[i]),
                "beta": float(state.beta[i]),
                "p_best": float(stop.p_best[i]),
            }
        )
    return {
        "experiment": exp,
        "arms": arms,
        "leader": int(stop.leader),
        "value_remaining_95": float(stop.value_remaining_95),
        "conclusive": bool(stop.conclusive),
        "conclusive_reason": stop.reason,
        "pending": int(r.zcard(store.PENDING)),
        "paused_windows": int(r.zcard(store.PAUSED)),
        "impressions": int(state.impressions.sum()),
        "clicks": int(state.clicks.sum()),
        "dismissals": int(state.dismissals.sum()),
    }
