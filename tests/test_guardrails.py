import numpy as np

from adbandit.guardrails import DismissGuardrail, StoppingRule
from adbandit.posterior import ArmState, BetaPrior


def test_guardrail_pauses_only_confidently_bad_arms():
    guard = DismissGuardrail(tau=0.02, min_impressions=300, confidence=0.95)
    impressions = np.array([1000, 1000, 200, 1000])
    dismissals = np.array([60, 15, 40, 25])
    # arm 0: 6% dismiss rate -> pause; arm 1: 1.5% -> keep;
    # arm 2: too few impressions; arm 3: 2.5%, not confidently above 2%
    assert guard.should_pause(impressions, dismissals).tolist() == [True, False, False, False]


def state_with(ctrs, n) -> ArmState:
    state = ArmState(len(ctrs), BetaPrior(1, 1))
    for arm, ctr in enumerate(ctrs):
        clicks = int(round(ctr * n))
        state.record([arm] * n, [1] * clicks + [0] * (n - clicks))
    return state


def test_not_conclusive_before_the_minimum():
    rule = StoppingRule(min_leader_impressions=2000)
    check = rule.evaluate(state_with([0.2, 0.02], 500), np.random.default_rng(0))
    assert check.leader == 0 and check.p_best[0] > 0.99
    assert not check.conclusive


def test_conclusive_on_p_best_with_a_clear_winner():
    rule = StoppingRule(min_leader_impressions=2000)
    check = rule.evaluate(state_with([0.08, 0.05, 0.03], 5000), np.random.default_rng(0))
    assert check.conclusive and check.reason == "p_best" and check.leader == 0


def test_near_tie_concludes_on_value_remaining():
    rule = StoppingRule(min_leader_impressions=2000)
    check = rule.evaluate(state_with([0.0500, 0.0499], 2_000_000), np.random.default_rng(0))
    assert check.p_best.max() < 0.95
    assert check.conclusive and check.reason == "value_remaining"


def test_guardrail_never_pauses_below_two_active_arms():
    guard = DismissGuardrail()
    impressions = np.full(4, 1000)
    dismissals = np.array([100, 80, 60, 5])  # three arms clearly disliked
    active = np.ones(4, dtype=bool)
    paused = guard.arms_to_pause(impressions, dismissals, active, keep_at_least=2)
    assert paused == [0, 1]  # worst first, and two arms stay active
    active[paused] = False
    assert guard.arms_to_pause(impressions, dismissals, active, keep_at_least=2) == []


def test_no_winner_while_an_active_arm_is_still_learning():
    rule = StoppingRule(min_leader_impressions=2000)
    state = state_with([0.08, 0.05, 0.03, 0.02], 5000)
    state.impressions[3] = 5  # arm 3 has only 5 finished windows
    rng = np.random.default_rng(0)
    assert not rule.evaluate(state, rng).conclusive
    state.active[3] = False  # a paused arm doesn't hold the experiment open
    assert rule.evaluate(state, rng).conclusive
