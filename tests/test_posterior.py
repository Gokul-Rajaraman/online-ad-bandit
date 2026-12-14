import numpy as np
import pytest

from adbandit.posterior import ArmState, BetaPrior, best_arm_summary


def test_record_updates_posterior_and_raw_counts():
    state = ArmState(3, BetaPrior(1, 1))
    state.record([0, 0, 1, 2, 2, 2], [1, 0, 1, 0, 0, 1])
    assert state.alpha.tolist() == [2, 2, 2]
    assert state.beta.tolist() == [2, 1, 3]
    assert state.impressions.tolist() == [2, 1, 3]
    assert state.clicks.tolist() == [1, 1, 1]


def test_record_with_no_outcomes_is_a_no_op():
    state = ArmState(2)
    state.record([], [])
    assert state.impressions.sum() == 0


def test_decay_shrinks_evidence_but_not_raw_counts():
    state = ArmState(1, BetaPrior(1, 1))
    state.record([0] * 10, [1] * 4 + [0] * 6)
    state.decay(0.5)
    assert state.alpha[0] == pytest.approx(1 + 2)
    assert state.beta[0] == pytest.approx(1 + 3)
    assert state.impressions[0] == 10


def test_dict_round_trip():
    state = ArmState(4)
    state.record([1, 2], [1, 0])
    state.record_dismissal(3)
    state.active[0] = False
    copy = ArmState.from_dict(state.to_dict())
    for name in ("successes", "failures", "impressions", "clicks", "dismissals", "active"):
        assert np.array_equal(getattr(copy, name), getattr(state, name))
    assert copy.prior == state.prior


def test_credible_interval_brackets_the_mean():
    state = ArmState(2)
    state.record([0] * 1000 + [1] * 1000, [1] * 50 + [0] * 950 + [1] * 20 + [0] * 980)
    low, high = state.credible_interval()
    assert np.all(low < state.mean()) and np.all(state.mean() < high)


def test_best_arm_summary_finds_a_clear_winner():
    rng = np.random.default_rng(0)
    alpha = np.array([600.0, 300.0, 300.0])
    beta = np.array([9400.0, 9700.0, 9700.0])
    summary = best_arm_summary(alpha, beta, rng)
    assert summary.leader == 0
    assert summary.p_best[0] > 0.99
    assert summary.value_remaining_95 < 0.01


def test_best_arm_summary_ignores_inactive_arms():
    rng = np.random.default_rng(0)
    alpha = np.array([600.0, 300.0, 200.0])
    beta = np.array([9400.0, 9700.0, 9800.0])
    active = np.array([False, True, True])
    summary = best_arm_summary(alpha, beta, rng, active)
    assert summary.p_best[0] == 0
    assert summary.leader == 1
    assert summary.p_best.sum() == pytest.approx(1.0)
