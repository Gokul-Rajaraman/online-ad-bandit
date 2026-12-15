"""Numbers and figures for the stats page, computed in Python.

`summary(exp)` is the light version the game page polls every 3 s: per-arm estimates and totals.
`full(exp)` adds the experiment's history and every chart, as Plotly figure dicts built by
`adbandit.figures`. Both are cached in Redis for two seconds, so many people watching cost the same
as one, and the worker drops the cache whenever it changes the counts.
"""

from __future__ import annotations

import json
from datetime import timedelta

import numpy as np
from django.conf import settings
from django.db.models import Count
from django.utils import timezone

from adbandit import LEARNING_SHOWINGS, StoppingRule, figures, load_scenario
from ads import experiments, store
from ads.catalog import catalog
from ads.models import Click, Experiment, Impression
from ads.serving import read_state

STOPPING = StoppingRule()


def _cached(key: str, compute) -> dict:
    r = store.client()
    cached = r.get(key)
    if cached:
        return json.loads(cached)
    data = compute()
    r.set(key, json.dumps(data), ex=settings.STATS_CACHE_SECONDS)
    return data


def summary(exp: int) -> dict:
    return _cached(store.stats_key(exp), lambda: _summary(exp))


def full(exp: int) -> dict:
    return _cached(store.stats_key(exp) + ":full", lambda: _full(exp))


def _summary(exp: int) -> dict:
    r = store.client()
    state = read_state(exp, r)
    rng = np.random.default_rng()
    stop = STOPPING.evaluate(state, rng)  # also gives P(best) and value remaining
    lo, hi = state.credible_interval()
    mean = state.mean()
    counts = r.hgetall(store.arms_key(exp))
    arms = []
    for a in catalog():
        i = a.id
        n = int(state.impressions[i])
        arms.append(
            {
                "arm": i,
                "label": a.label,
                "short_label": a.short_label,
                "photo_type": a.photo_type,
                "style": a.style,
                "status": "active" if state.active[i] else "paused",
                # Still in the learning phase: shown first, before Thompson sampling may push it aside.
                "learning": bool(state.active[i] and state.showings()[i] < LEARNING_SHOWINGS),
                "served": int(counts.get(f"{i}:n", 0)),
                "impressions": n,
                "clicks": int(state.clicks[i]),
                "dismissals": int(state.dismissals[i]),
                "ctr": float(state.clicks[i] / n) if n else None,
                "dismiss_rate": float(state.dismissals[i] / n) if n else None,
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
        "learning_showings": LEARNING_SHOWINGS,
    }


def _full(exp_id: int) -> dict:
    data = _summary(exp_id)
    exp = Experiment.objects.get(pk=exp_id)
    arms = data["arms"]
    alpha = np.array([a["alpha"] for a in arms])
    beta = np.array([a["beta"] for a in arms])
    active = [a["status"] == "active" for a in arms]
    photo_types = [a["photo_type"] for a in arms]
    styles = [a["style"] for a in arms]
    labels = [a["short_label"] for a in arms]
    scenario = _scenario(exp)

    snaps = list(exp.snapshots.order_by("at").values("at", "served", "regret", "uniform_regret"))
    times = [s["at"].isoformat() for s in snaps]
    served = np.array([s["served"] for s in snaps], dtype=float).reshape(len(snaps), len(arms))
    per_interval = np.diff(np.vstack([np.zeros(len(arms)), served]), axis=0) if snaps else served

    imps = Impression.objects.filter(experiment_id=exp_id)
    counted = Click.objects.filter(impression__experiment_id=exp_id, late=False)
    by_position = {row["position"]: row["n"] for row in imps.values("position").annotate(n=Count("pk"))}
    clicks_by_position = {
        row["impression__position"]: row["n"]
        for row in counted.values("impression__position").annotate(n=Count("pk"))
    }
    pos_n = [by_position.get("left", 0), by_position.get("right", 0)]
    pos_c = [clicks_by_position.get("left", 0), clicks_by_position.get("right", 0)]
    delays = np.array(counted.values_list("delay_ms", flat=True), dtype=float) / 1000
    late = Click.objects.filter(impression__experiment_id=exp_id, late=True).count()

    visitors = {
        row["visitor__is_bot"]: row["n"] for row in imps.values("visitor__is_bot").annotate(n=Count("pk"))
    }
    visitor_clicks = {
        row["impression__visitor__is_bot"]: row["n"]
        for row in counted.values("impression__visitor__is_bot").annotate(n=Count("pk"))
    }

    expected_ratio = None
    if scenario is not None and exp.kind == Experiment.Kind.BOTS:
        b = scenario.bias_mean
        expected_ratio = (1 + b) / (1 - b)

    rng = np.random.default_rng(0)
    figs = {
        "posteriors": figures.posteriors(alpha, beta, photo_types, styles, active),
        "worn_vs_shoe": figures.worn_vs_shoe(alpha, beta, photo_types, styles, rng),
        "position": figures.position(pos_n, pos_c, expected_ratio),
        "click_delay": figures.click_delay(delays, late, settings.CLICK_WINDOW_SECONDS),
    }
    if len(snaps) >= 2:
        figs["traffic"] = figures.traffic(times, per_interval, labels)
        if exp.kind == Experiment.Kind.BOTS and any(s["regret"] for s in snaps):
            figs["regret"] = figures.regret(
                times, [s["regret"] for s in snaps], [s["uniform_regret"] for s in snaps]
            )

    r = store.client()
    latencies = np.array(r.lrange(store.SLOTS_MS, 0, -1), dtype=float)
    last_id = r.get(store.WORKER_LAST_ID) or "0-0"
    backlog = len(r.xrange(store.EVENTS, min=f"({last_id}", count=10_000))
    minute_ago = timezone.now() - timedelta(minutes=1)

    data.update(
        {
            "experiment_info": {
                "id": exp.id,
                "name": exp.name,
                "kind": exp.kind,
                "scenario": exp.scenario,
                "status": exp.status,
                "created_at": exp.created_at.isoformat(),
                "concluded_at": exp.concluded_at.isoformat() if exp.concluded_at else None,
                "conclusive_leader": exp.config.get("leader"),
            },
            "visitors": {
                "humans": {"impressions": visitors.get(False, 0), "clicks": visitor_clicks.get(False, 0)},
                "bots": {"impressions": visitors.get(True, 0), "clicks": visitor_clicks.get(True, 0)},
            },
            "worn_better": figures.p_worn_better(alpha, beta, photo_types, styles, rng),
            "pauses": [
                {
                    "arm": p.arm_id,
                    "paused_at": p.paused_at.isoformat(),
                    "impressions": p.impressions,
                    "dismissals": p.dismissals,
                }
                for p in exp.pauses.all()
            ],
            "health": {
                "pending_windows": data["pending"],
                "paused_windows": data["paused_windows"],
                "event_backlog": backlog,
                "slots_ms_p50": float(np.percentile(latencies, 50)) if len(latencies) else None,
                "slots_ms_p99": float(np.percentile(latencies, 99)) if len(latencies) else None,
                "impressions_last_minute": imps.filter(served_at__gte=minute_ago).count(),
            },
            "bots": experiments.bots_status(),
            "figures": figs,
        }
    )
    return data


def _scenario(exp: Experiment):
    try:
        return load_scenario(exp.scenario)
    except (FileNotFoundError, ValueError):
        return None
