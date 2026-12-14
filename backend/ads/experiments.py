"""Experiments: start fresh, switch back to an old one, delete one.

Postgres is the source of truth for which experiment is active; Redis holds a copy of the pointer
for the request path. Creating or resuming an experiment is the one time something other than the
worker writes posterior counts: it sets up the starting state before any traffic reaches it.
"""

from __future__ import annotations

import re

from django.conf import settings
from django.db import transaction
from django.db.models import Count
from django.utils import timezone

from adbandit import load_scenario
from ads import store
from ads.catalog import catalog
from ads.models import ArmPause, Click, Dismissal, Experiment, Impression


class ExperimentError(Exception):
    pass


def create(name: str, kind: str = Experiment.Kind.BOTS, scenario: str = "default") -> Experiment:
    """Create an experiment at the prior, make it active, and archive the previous one."""
    if kind not in Experiment.Kind.values:
        raise ExperimentError(f"kind must be one of {Experiment.Kind.values}")
    try:
        if not re.fullmatch(r"[a-z_]{1,40}", scenario):  # bundled names only, never a file path
            raise ValueError(scenario)
        load_scenario(scenario)
    except (FileNotFoundError, ValueError) as e:
        raise ExperimentError(f"unknown scenario {scenario!r}") from e
    with transaction.atomic():
        _archive_active()
        exp = Experiment.objects.create(
            name=name or "Untitled",
            kind=kind,
            scenario=scenario,
            bot_rate="off" if kind == Experiment.Kind.LIVE else "slow",
            status=Experiment.Status.ACTIVE,
            activated_at=timezone.now(),
        )
    r = store.client()
    pipe = r.pipeline(transaction=True)
    pipe.delete(store.arms_key(exp.id), store.status_key(exp.id))
    pipe.hset(store.arms_key(exp.id), mapping=_zero_counts())
    pipe.set(store.ACTIVE, exp.id)
    pipe.delete(store.BOTS_RUN)  # bots belong to the experiment they were started for
    pipe.execute()
    return exp


def activate(exp_id: int) -> Experiment:
    """Make an archived experiment active again. Its posterior is rebuilt if Redis lost it."""
    with transaction.atomic():
        exp = Experiment.objects.select_for_update().filter(pk=exp_id).first()
        if exp is None:
            raise ExperimentError("no such experiment")
        if exp.status != Experiment.Status.ACTIVE:
            _archive_active()
            exp.status = Experiment.Status.ACTIVE
            exp.activated_at = timezone.now()
            exp.archived_at = None
            exp.save()
    r = store.client()
    if not r.exists(store.arms_key(exp.id)):
        rebuild(exp.id)
    r.set(store.ACTIVE, exp.id)
    r.delete(store.BOTS_RUN)
    return exp


def delete(exp_id: int) -> None:
    """Delete an archived experiment and everything recorded under it."""
    exp = Experiment.objects.filter(pk=exp_id).first()
    if exp is None:
        raise ExperimentError("no such experiment")
    if exp.status == Experiment.Status.ACTIVE:
        raise ExperimentError("the active experiment can't be deleted; make another one active first")
    exp.delete()  # cascades to impressions, clicks, dismissals, pauses
    r = store.client()
    keys = [store.arms_key(exp_id), store.status_key(exp_id), store.stats_key(exp_id), store.stats_key(exp_id) + ":full"]
    keys += list(r.scan_iter(match=f"exp:{exp_id}:user:*", count=500))
    r.delete(*keys)


def rebuild(exp_id: int) -> dict:
    """Recompute an experiment's Redis state from Postgres and write it. Returns the counts."""
    counts = _zero_counts()
    for row in Click.objects.filter(impression__experiment_id=exp_id, late=False).values(
        "impression__arm_id"
    ).annotate(n=Count("pk")):
        counts[f"{row['impression__arm_id']}:s"] = row["n"]
    for row in Impression.objects.filter(experiment_id=exp_id, reward=0).values("arm_id").annotate(
        n=Count("pk")
    ):
        counts[f"{row['arm_id']}:f"] = row["n"]
    for row in Impression.objects.filter(experiment_id=exp_id).values("arm_id", "visitor__is_bot").annotate(
        n=Count("pk")
    ):
        counts[f"{row['arm_id']}:n"] += row["n"]
        if row["visitor__is_bot"]:
            counts[f"{row['arm_id']}:nb"] += row["n"]
    for row in Dismissal.objects.filter(impression__experiment_id=exp_id).values(
        "impression__arm_id"
    ).annotate(n=Count("pk")):
        counts[f"{row['impression__arm_id']}:d"] = row["n"]
    paused = {str(p.arm_id): "paused" for p in ArmPause.objects.filter(experiment_id=exp_id)}

    dismissed_sets: dict[str, set[str]] = {}
    for user, arm in Dismissal.objects.filter(impression__experiment_id=exp_id).values_list(
        "impression__visitor_id", "impression__arm_id"
    ):
        dismissed_sets.setdefault(str(user), set()).add(str(arm))

    r = store.client()
    pipe = r.pipeline(transaction=True)
    pipe.delete(store.arms_key(exp_id), store.status_key(exp_id))
    pipe.hset(store.arms_key(exp_id), mapping=counts)
    if paused:
        pipe.hset(store.status_key(exp_id), mapping=paused)
    for user, arms in dismissed_sets.items():
        key = store.dismissed_key(exp_id, user)
        pipe.delete(key)
        pipe.sadd(key, *arms)
        pipe.expire(key, settings.DISMISSED_TTL_SECONDS)
    pipe.execute()
    return counts


BOT_RATES = ("slow", "fast")
MAX_BOT_MINUTES = 15


def start_bots(minutes: float, rate: str) -> dict:
    """Run bots on the active experiment for a while. Live experiments are for real visitors only."""
    exp_id = active_id()
    exp = Experiment.objects.filter(pk=exp_id).first() if exp_id is not None else None
    if exp is None:
        raise ExperimentError("no active experiment")
    if exp.kind == Experiment.Kind.LIVE:
        raise ExperimentError("bots can't run on a live experiment; its data comes from real visitors only")
    if rate not in BOT_RATES:
        raise ExperimentError(f"rate must be one of {BOT_RATES}")
    if not 0 < minutes <= MAX_BOT_MINUTES:
        raise ExperimentError(f"minutes must be between 0 and {MAX_BOT_MINUTES}")
    run = {"experiment": exp.id, "scenario": exp.scenario, "rate": rate, "until": repr(store.now() + 60 * minutes)}
    r = store.client()
    pipe = r.pipeline(transaction=True)
    pipe.delete(store.BOTS_RUN)
    pipe.hset(store.BOTS_RUN, mapping=run)
    pipe.execute()
    Experiment.objects.filter(pk=exp.id).update(bot_rate=rate)
    return bots_status()


def stop_bots() -> dict:
    store.client().delete(store.BOTS_RUN)
    return bots_status()


def bots_status() -> dict:
    run = store.client().hgetall(store.BOTS_RUN)
    if not run or float(run["until"]) <= store.now():
        return {"running": False}
    return {
        "running": True,
        "experiment": int(run["experiment"]),
        "scenario": run["scenario"],
        "rate": run["rate"],
        "seconds_left": round(float(run["until"]) - store.now()),
    }


def active_id() -> int | None:
    value = store.client().get(store.ACTIVE)
    return int(value) if value is not None else None


def _archive_active() -> None:
    Experiment.objects.filter(status=Experiment.Status.ACTIVE).update(
        status=Experiment.Status.ARCHIVED, archived_at=timezone.now()
    )


def _zero_counts() -> dict:
    return {f"{a.id}:{c}": 0 for a in catalog() for c in ("s", "f", "d", "n", "nb")}
