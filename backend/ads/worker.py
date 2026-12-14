"""The worker: the only process that changes the posteriors.

Each step it
  1. reads new events from the Redis stream and saves them to Postgres,
  2. adds counted clicks and dismissals to the posterior counts,
  3. closes click windows whose 15 s are up, and windows paused for too long, as no-clicks,
  4. every few seconds, runs the dismiss-rate guardrail on the active experiment.

Saving to Postgres is idempotent, and the counts move in the same Redis transaction as the stream
position, so a crash in the middle of a batch never counts an event twice.
"""

from __future__ import annotations

import logging
import time
import uuid
from datetime import UTC, datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from functools import lru_cache

import numpy as np

from adbandit import DismissGuardrail, StoppingRule, load_scenario
from adbandit.figures import uniform_regret_increment
from ads import store
from ads.catalog import catalog
from ads.models import ArmPause, Click, Dismissal, Experiment, Impression, Snapshot, Visitor
from ads.serving import read_state

log = logging.getLogger("ads.worker")
GUARDRAIL = DismissGuardrail()
STOPPING = StoppingRule()


@lru_cache(maxsize=16)
def _truth(scenario: str):
    """The scenario's true CTRs and best-pair value. Only used to score bot traffic (regret)."""
    try:
        sc = load_scenario(scenario)
    except (FileNotFoundError, ValueError):
        return None
    return np.asarray(sc.ctrs_at(0.0)), sc.best_pair_value(0.0)


def _dt(epoch: str | float) -> datetime:
    return datetime.fromtimestamp(float(epoch), tz=UTC)


class Worker:
    def __init__(self, batch: int = 500):
        self.batch = batch
        self.last_guardrail = 0.0
        self.last_snapshot = 0.0

    def run_forever(self, block_ms: int = 1000) -> None:
        log.info("worker started")
        while True:
            try:
                self.step(block_ms=block_ms)
            except KeyboardInterrupt:
                raise
            except Exception:  # keep going; the next step retries from the saved stream position
                log.exception("worker step failed")
                time.sleep(1)

    def step(self, now: float | None = None, block_ms: int | None = None) -> None:
        self.consume(block_ms)
        t = store.now() if now is None else now
        self.close_due(t)
        if t - self.last_guardrail >= settings.GUARDRAIL_EVERY_SECONDS:
            self.run_guardrail()
            self.last_guardrail = t
        if t - self.last_snapshot >= settings.SNAPSHOT_EVERY_SECONDS:
            self.snapshot()
            self.last_snapshot = t

    def drain(self, now: float | None = None) -> None:
        """Process everything currently waiting (used by tests and management commands)."""
        while self.consume(None):
            pass
        self.close_due(store.now() if now is None else now)
        while self.consume(None):  # the close events just written
            pass

    # --- events ---------------------------------------------------------------------------

    def consume(self, block_ms: int | None) -> int:
        r = store.client()
        last = r.get(store.WORKER_LAST_ID) or "0-0"
        resp = r.xread({store.EVENTS: last}, count=self.batch, block=block_ms)
        if not resp:
            return 0
        entries = resp[0][1]
        live = self._persist([e for _, e in entries])

        pipe = r.pipeline(transaction=True)
        for _, e in entries:
            exp = int(e["experiment"])
            if exp not in live:
                continue  # its experiment was deleted while the event was in flight
            if e["type"] == "impression":
                pipe.hincrby(store.arms_key(exp), f"{e['arm']}:n", 1)
                if e["bot"] == "1":
                    pipe.hincrby(store.arms_key(exp), f"{e['arm']}:nb", 1)
            elif e["type"] == "click" and e["outcome"] == "counted":
                pipe.hincrby(store.arms_key(exp), f"{e['arm']}:s", 1)
            elif e["type"] == "dismiss":
                pipe.hincrby(store.arms_key(exp), f"{e['arm']}:d", 1)
        # Counts changed (close events stand for no-clicks the close script already added), so the
        # cached stats are stale. Dropping them means the next stats request shows this batch.
        for exp in live:
            pipe.delete(store.stats_key(exp), store.stats_key(exp) + ":full")
        pipe.set(store.WORKER_LAST_ID, entries[-1][0])
        pipe.xtrim(store.EVENTS, maxlen=100_000, approximate=True)
        pipe.execute()
        return len(entries)

    @transaction.atomic
    def _persist(self, events: list[dict]) -> set[int]:
        """Save a batch to Postgres. Returns the ids of experiments that still exist."""
        exp_ids = {int(e["experiment"]) for e in events}
        live = set(Experiment.objects.filter(id__in=exp_ids).values_list("id", flat=True))
        events = [e for e in events if int(e["experiment"]) in live]

        impressions = [e for e in events if e["type"] == "impression"]
        if impressions:
            Visitor.objects.bulk_create(
                [Visitor(id=uuid.UUID(e["user"]), is_bot=e["bot"] == "1") for e in impressions],
                ignore_conflicts=True,
            )
            Impression.objects.bulk_create(
                [
                    Impression(
                        id=uuid.UUID(e["imp"]),
                        experiment_id=int(e["experiment"]),
                        policy=e["policy"],
                        visitor_id=uuid.UUID(e["user"]),
                        session=uuid.UUID(e["session"]) if e["session"] else None,
                        arm_id=int(e["arm"]),
                        creative_id=int(e["creative"]),
                        position=e["position"],
                        sampled_theta=float(e["theta"]),
                        served_at=_dt(e["served_at"]),
                        deadline_at=_dt(e["deadline"]),
                    )
                    for e in impressions
                ],
                ignore_conflicts=True,
            )

        clicks = [e for e in events if e["type"] == "click"]
        if clicks:
            Click.objects.bulk_create(
                [
                    Click(
                        impression_id=uuid.UUID(e["imp"]),
                        clicked_at=_dt(e["at"]),
                        delay_ms=max(0, round((float(e["at"]) - float(e["served_at"])) * 1000)),
                        late=e["outcome"] != "counted",
                    )
                    for e in clicks
                ],
                ignore_conflicts=True,
            )

        dismissals = [e for e in events if e["type"] == "dismiss"]
        if dismissals:
            Dismissal.objects.bulk_create(
                [Dismissal(impression_id=uuid.UUID(e["imp"]), dismissed_at=_dt(e["at"])) for e in dismissals],
                ignore_conflicts=True,
            )
            Impression.objects.filter(id__in=[e["imp"] for e in dismissals]).update(dismissed=True)

        closes = [e for e in events if e["type"] == "close"]
        for e in closes:
            Impression.objects.filter(id=e["imp"], reward__isnull=True).update(
                reward=int(e["reward"]), attributed_at=_dt(e["at"])
            )
        return live

    # --- click windows --------------------------------------------------------------------

    def close_due(self, now: float) -> int:
        r = store.client()
        close = store.script("close")
        keys = [store.PENDING, store.PAUSED, store.EVENTS]
        due = r.zrangebyscore(store.PENDING, "-inf", now, start=0, num=1000)
        stale = r.zrangebyscore(store.PAUSED, "-inf", now - settings.PAUSE_LIMIT_SECONDS, start=0, num=1000)
        if not due and not stale:
            return 0
        pipe = r.pipeline(transaction=False)
        for imp in due:
            close(keys=keys, args=[imp, repr(now), "due", settings.PAUSE_LIMIT_SECONDS], client=pipe)
        for imp in stale:
            close(keys=keys, args=[imp, repr(now), "stale", settings.PAUSE_LIMIT_SECONDS], client=pipe)
        return sum(1 for res in pipe.execute() if res >= 0)

    # --- snapshots and the stopping rule ---------------------------------------------------

    def snapshot(self) -> Snapshot | None:
        """Record the active experiment's state, if anything was served since the last snapshot.

        Also marks the moment the experiment first becomes conclusive (section 7.2 of the design).
        """
        r = store.client()
        exp_id = r.get(store.ACTIVE)
        if exp_id is None:
            return None
        exp = Experiment.objects.filter(pk=int(exp_id)).first()
        if exp is None:
            return None
        counts = r.hgetall(store.arms_key(exp.id))
        n_arms = len(catalog())
        served = [int(counts.get(f"{a}:n", 0)) for a in range(n_arms)]
        served_bot = [int(counts.get(f"{a}:nb", 0)) for a in range(n_arms)]
        last = exp.snapshots.order_by("-at").first()
        if last is not None and last.served == served:
            return None  # no traffic since the last one; don't fill the table while idle
        if last is None and not any(served):
            return None

        state = read_state(exp.id, r)
        check = STOPPING.evaluate(state, np.random.default_rng())
        regret, uniform = (last.regret, last.uniform_regret) if last else (0.0, 0.0)
        truth = _truth(exp.scenario) if exp.kind == Experiment.Kind.BOTS else None
        if truth is not None:
            pop, best = truth
            new_bot = np.array(served_bot) - np.array(last.served_bot if last else [0] * n_arms)
            regret += float((new_bot * (best / 2 - pop)).sum())
            uniform += uniform_regret_increment(new_bot.sum() / 2, pop)
        now = timezone.now()
        snap = Snapshot.objects.create(
            experiment=exp,
            at=now,
            served=served,
            served_bot=served_bot,
            successes=state.successes.astype(int).tolist(),
            failures=state.failures.astype(int).tolist(),
            dismissals=state.dismissals.tolist(),
            p_best=[round(float(p), 4) for p in check.p_best],
            value_remaining=float(check.value_remaining_95),
            regret=regret,
            uniform_regret=uniform,
        )
        if check.conclusive and exp.concluded_at is None:
            Experiment.objects.filter(pk=exp.id, concluded_at__isnull=True).update(
                concluded_at=now, config={**exp.config, "conclusive_reason": check.reason, "leader": check.leader}
            )
            log.info("experiment %s is conclusive (%s): arm %s", exp.id, check.reason, check.leader)
        return snap

    # --- guardrail ------------------------------------------------------------------------

    def run_guardrail(self) -> list[int]:
        """Pause arms whose dismiss rate is clearly above the threshold. Returns newly paused arms."""
        r = store.client()
        exp = r.get(store.ACTIVE)
        if exp is None:
            return []
        exp = int(exp)
        state = read_state(exp, r)
        to_pause = GUARDRAIL.arms_to_pause(state.impressions, state.dismissals, state.active, keep_at_least=2)
        if not to_pause:
            return []
        if not Experiment.objects.filter(pk=exp).exists():
            return []
        now = timezone.now()
        for arm in to_pause:
            ArmPause.objects.get_or_create(
                experiment_id=exp,
                arm_id=arm,
                defaults={
                    "paused_at": now,
                    "impressions": int(state.impressions[arm]),
                    "dismissals": int(state.dismissals[arm]),
                },
            )
        r.hset(store.status_key(exp), mapping={str(a): "paused" for a in to_pause})
        r.delete(store.stats_key(exp), store.stats_key(exp) + ":full")
        log.info("experiment %s: paused arms %s", exp, to_pause)
        return to_pause
