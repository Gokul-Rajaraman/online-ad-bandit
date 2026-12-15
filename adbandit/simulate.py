"""Offline, event-driven simulation of the whole serving loop.

Bots arrive and see a new pair of ads every rotation, clicking or dismissing after a delay.
A click inside its window updates the posterior immediately; an impression with no click counts
as a failure when its window closes, on the next 1-second tick. The live worker follows the same
rules. Time is simulated, so an hour of traffic takes a second or two.

Three independent random streams keep comparisons fair. The traffic stream (arrivals, sessions,
bot preferences) is identical for every policy run with the same seed, so policies face the same
visitors. Bot reactions and policy draws use their own streams.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import numpy as np

from adbandit.attribution import AttributionBook, ClickOutcome, Impression
from adbandit.bots import Bot, new_bot
from adbandit.guardrails import DismissGuardrail, StoppingRule
from adbandit.policies import Policy
from adbandit.posterior import ArmState, BetaPrior
from adbandit.scenarios import Scenario

_ARRIVAL, _SESSION, _PAGEVIEW, _CLICK, _DISMISS = range(5)
_POSITIONS = ("left", "right")


@dataclass(frozen=True)
class SimConfig:
    window: float = 15.0
    tick: float = 1.0
    snapshot_every: float = 10.0
    slots: int = 2
    prior: BetaPrior = BetaPrior()
    stopping: StoppingRule = StoppingRule()
    guardrail: DismissGuardrail | None = DismissGuardrail()


@dataclass
class SimResult:
    scenario: str
    policy: str
    seed: int
    arm_ctrs_end: np.ndarray
    times: np.ndarray  # snapshot times (s)
    regret: np.ndarray  # cumulative pseudo-regret at each snapshot
    pageviews: np.ndarray  # cumulative page views at each snapshot
    traffic: np.ndarray  # (snapshots, arms): impressions served since the previous snapshot
    means: np.ndarray  # (snapshots, arms): posterior mean CTR
    p_best: np.ndarray  # (snapshots, arms)
    value_remaining: np.ndarray  # (snapshots,)
    conclusive_at: float | None = None
    conclusive_leader: int | None = None
    conclusive_reason: str = ""
    conclusive_correct: bool | None = None
    paused: dict[int, float] = field(default_factory=dict)
    clicks_counted: int = 0
    clicks_late: int = 0
    dismissals: int = 0
    click_delays: np.ndarray = field(default_factory=lambda: np.zeros(0))
    position_impressions: np.ndarray = field(default_factory=lambda: np.zeros((2, 0)))
    position_clicks: np.ndarray = field(default_factory=lambda: np.zeros((2, 0)))
    bot_bias_mean: float = 0.0
    final_state: dict = field(default_factory=dict)


def simulate(
    scenario: Scenario,
    policy: Policy,
    seed: int = 0,
    config: SimConfig = SimConfig(),
) -> SimResult:
    seeds = np.random.SeedSequence(seed).spawn(3)
    rng_traffic, rng_react, rng_policy = (np.random.default_rng(s) for s in seeds)

    n_arms = scenario.n_arms
    state = ArmState(n_arms, config.prior)
    book = AttributionBook(window=config.window)
    bots: dict[str, Bot] = {}

    events: list[tuple[float, int, int, object]] = []
    seq = 0

    def push(t: float, kind: int, payload: object) -> None:
        nonlocal seq
        heapq.heappush(events, (t, seq, kind, payload))
        seq += 1

    # Running totals
    regret_total = 0.0
    pageviews = 0
    next_imp_id = 0
    traffic_interval = np.zeros(n_arms, dtype=np.int64)
    pos_imps = np.zeros((2, n_arms), dtype=np.int64)
    pos_clicks = np.zeros((2, n_arms), dtype=np.int64)
    click_delays: list[float] = []
    result_paused: dict[int, float] = {}
    counted = late = dismissals = 0

    # Snapshot series
    snap_t, snap_regret, snap_pv, snap_traffic, snap_means, snap_pbest, snap_vr = ([] for _ in range(7))
    conclusive: dict = {}

    # Ground truth only changes at drift events, so cache it between them.
    change_times = sorted({d.at for d in scenario.drifts})
    truth = {"until": -np.inf, "pop": None, "best": 0.0}

    def ground_truth(t: float) -> tuple[np.ndarray, float]:
        if t >= truth["until"]:
            truth["pop"] = scenario.ctrs_at(t)
            truth["best"] = scenario.best_pair_value(t, config.slots)
            truth["until"] = next((c for c in change_times if c > t), np.inf)
        return truth["pop"], truth["best"]

    def serve(t: float, bot: Bot) -> None:
        nonlocal regret_total, pageviews, next_imp_id
        arms = policy.select(state, config.slots, rng_policy, exclude=bot.dismissed)
        order = rng_policy.permutation(len(arms))
        positions = [_POSITIONS[i] for i in order]
        pop, best = ground_truth(t)
        regret_total += best - float(pop[arms].sum())
        pageviews += 1
        imp_ids = []
        for arm, position in zip(arms, positions):
            imp = Impression(
                id=next_imp_id, arm=arm, position=position, served_at=t,
                deadline=t + config.window, user_id=bot.user_id,
            )
            next_imp_id += 1
            book.add(imp)
            imp_ids.append(imp.id)
            traffic_interval[arm] += 1
            state.served[arm] += 1
            pos_imps[_POSITIONS.index(position), arm] += 1
        for r in bot.react(arms, positions, pop, scenario, rng_react):
            push(t + r.delay, _CLICK if r.kind == "click" else _DISMISS, (imp_ids[r.slot], bot.user_id))

    def tick(now: float) -> None:
        # Clicks were already credited when they happened. A closed window that never got a click
        # is now a confirmed failure.
        unclicked = [imp.arm for imp in book.close_due(now) if imp.reward == 0]
        policy.on_tick(state, config.tick)
        if unclicked:
            state.record(unclicked, [0] * len(unclicked))

    def snapshot(now: float) -> None:
        if config.guardrail is not None:
            pause = config.guardrail.arms_to_pause(
                state.impressions, state.dismissals, state.active, keep_at_least=config.slots
            )
            for arm in pause:
                state.active[arm] = False
                result_paused[int(arm)] = now
        check = config.stopping.evaluate(state, rng_policy)
        if check.conclusive and not conclusive:
            truth = int(np.argmax(scenario.ctrs_at(now)))
            conclusive.update(at=now, leader=check.leader, reason=check.reason, correct=check.leader == truth)
        snap_t.append(now)
        snap_regret.append(regret_total)
        snap_pv.append(pageviews)
        snap_traffic.append(traffic_interval.copy())
        traffic_interval[:] = 0
        snap_means.append(state.mean())
        snap_pbest.append(check.p_best)
        snap_vr.append(check.value_remaining_95)

    push(float(rng_traffic.exponential(1 / scenario.arrival_rate)), _ARRIVAL, None)
    next_tick = config.tick
    next_snapshot = config.snapshot_every
    n_bots = 0

    def advance_clock(until: float) -> None:
        nonlocal next_tick, next_snapshot
        while next_tick <= until:
            tick(next_tick)
            if next_tick >= next_snapshot - 1e-9:
                snapshot(next_tick)
                next_snapshot += config.snapshot_every
            next_tick += config.tick

    while events and events[0][0] <= scenario.duration:
        t, _, kind, payload = heapq.heappop(events)
        advance_clock(t)

        if kind == _ARRIVAL:
            user_id = f"bot-{n_bots}"
            n_bots += 1
            bots[user_id] = new_bot(user_id, scenario, rng_traffic)
            push(t, _SESSION, user_id)
            push(t + float(rng_traffic.exponential(1 / scenario.arrival_rate)), _ARRIVAL, None)

        elif kind == _SESSION:
            views = int(rng_traffic.geometric(1 / scenario.mean_pageviews))
            push(t, _PAGEVIEW, (payload, views))

        elif kind == _PAGEVIEW:
            user_id, remaining = payload
            serve(t, bots[user_id])
            if remaining > 1:
                push(t + scenario.rotation_seconds, _PAGEVIEW, (user_id, remaining - 1))
            elif rng_traffic.random() < scenario.return_prob:
                push(t + float(rng_traffic.exponential(scenario.return_gap_mean)), _SESSION, user_id)

        elif kind == _CLICK:
            imp_id, _user = payload
            imp = book.get(imp_id)
            outcome = book.click(imp_id, t)
            if imp is not None and outcome is not ClickOutcome.UNKNOWN:
                click_delays.append(t - imp.served_at)
            if outcome is ClickOutcome.COUNTED:
                # A click inside the window is final, so it updates the posterior right away;
                # only "no click" has to wait for the window to close.
                state.record([imp.arm], [1])
                counted += 1
                pos_clicks[_POSITIONS.index(imp.position), imp.arm] += 1
            elif outcome is ClickOutcome.LATE:
                late += 1

        elif kind == _DISMISS:
            imp_id, user_id = payload
            imp = book.get(imp_id)
            if imp is not None and book.dismiss(imp_id, t):
                dismissals += 1
                state.record_dismissal(imp.arm)
                bots[user_id].dismissed.add(imp.arm)

    advance_clock(scenario.duration)

    return SimResult(
        scenario=scenario.name,
        policy=policy.name,
        seed=seed,
        arm_ctrs_end=scenario.ctrs_at(scenario.duration),
        times=np.array(snap_t),
        regret=np.array(snap_regret),
        pageviews=np.array(snap_pv),
        traffic=np.array(snap_traffic),
        means=np.array(snap_means),
        p_best=np.array(snap_pbest),
        value_remaining=np.array(snap_vr),
        conclusive_at=conclusive.get("at"),
        conclusive_leader=conclusive.get("leader"),
        conclusive_reason=conclusive.get("reason", ""),
        conclusive_correct=conclusive.get("correct"),
        paused=result_paused,
        clicks_counted=counted,
        clicks_late=late,
        dismissals=dismissals,
        click_delays=np.array(click_delays),
        position_impressions=pos_imps,
        position_clicks=pos_clicks,
        bot_bias_mean=float(np.mean([b.bias for b in bots.values()])) if bots else 0.0,
        final_state=state.to_dict(),
    )
