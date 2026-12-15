import numpy as np
import pytest

from adbandit.policies import POLICIES, DiscountedThompson, make_policy
from adbandit.posterior import ArmState, BetaPrior


def strong_state() -> ArmState:
    """Arm 0 and 1 are clearly the best, with lots of data on every arm."""
    state = ArmState(5, BetaPrior(1, 1))
    ctrs = [0.10, 0.08, 0.03, 0.02, 0.01]
    for arm, ctr in enumerate(ctrs):
        clicks = int(ctr * 5000)
        state.record([arm] * 5000, [1] * clicks + [0] * (5000 - clicks))
    return state


@pytest.mark.parametrize("name", sorted(POLICIES))
def test_every_policy_returns_distinct_allowed_arms(name):
    rng = np.random.default_rng(1)
    policy = make_policy(name)
    state = strong_state()
    state.active[4] = False
    for _ in range(200):
        arms = policy.select(state, 2, rng, exclude={3})
        assert len(arms) == 2
        assert len(set(arms)) == 2
        assert not set(arms) & {3, 4}


@pytest.mark.parametrize("name", ["thompson", "thompson_discounted", "epsilon_greedy"])
def test_policies_exploit_strong_evidence(name):
    rng = np.random.default_rng(2)
    policy = make_policy(name)
    state = strong_state()
    picks = [tuple(sorted(policy.select(state, 2, rng))) for _ in range(500)]
    assert sum(p == (0, 1) for p in picks) / len(picks) > 0.85


def test_select_returns_fewer_arms_when_few_are_left():
    rng = np.random.default_rng(3)
    state = ArmState(3)
    state.active[:] = [True, False, False]
    for name in POLICIES:
        assert make_policy(name).select(state, 2, rng) == [0]


def test_ucb1_tries_unseen_arms_first():
    rng = np.random.default_rng(4)
    state = ArmState(4)
    state.record([0, 0, 1, 1], [1, 1, 1, 1])
    assert set(make_policy("ucb1").select(state, 2, rng)) == {2, 3}


def test_discounting_halves_evidence_after_one_half_life():
    state = ArmState(1, BetaPrior(1, 1))
    state.record([0] * 100, [1] * 20 + [0] * 80)
    policy = DiscountedThompson(half_life=60)
    for _ in range(60):
        policy.on_tick(state, 1.0)
    assert state.successes[0] == pytest.approx(10)
    assert state.failures[0] == pytest.approx(40)


def test_unknown_policy_name():
    with pytest.raises(ValueError, match="unknown policy"):
        make_policy("nope")


@pytest.mark.parametrize("name", sorted(POLICIES))
def test_visitor_who_dismissed_everything_still_gets_two_ads(name):
    rng = np.random.default_rng(5)
    state = strong_state()
    for _ in range(50):
        arms = make_policy(name).select(state, 2, rng, exclude={0, 1, 2, 3, 4})
        assert len(arms) == 2 and len(set(arms)) == 2


@pytest.mark.parametrize("name", sorted(POLICIES))
def test_dismissed_arms_fill_in_only_when_needed(name):
    rng = np.random.default_rng(6)
    state = strong_state()
    for _ in range(50):
        arms = make_policy(name).select(state, 2, rng, exclude={0, 1, 2, 3})
        assert 4 in arms  # the only arm not dismissed is always used


# --- learning phase ---------------------------------------------------------------------------


def test_learning_phase_shows_the_least_shown_arms_first():
    rng = np.random.default_rng(7)
    state = strong_state()
    state.served[:] = state.impressions
    state.served[3], state.served[4] = 3, 6  # arms 3 and 4 are still learning
    state.impressions[3], state.impressions[4] = 2, 5
    for _ in range(50):
        assert make_policy("thompson").select(state, 2, rng) == [3, 4]


def test_one_learning_arm_takes_one_slot_and_thompson_fills_the_other():
    rng = np.random.default_rng(8)
    state = strong_state()
    state.served[:] = state.impressions
    state.served[4], state.impressions[4] = 9, 8
    picks = [make_policy("thompson").select(state, 2, rng) for _ in range(200)]
    assert all(p[0] == 4 for p in picks)
    assert sum(p[1] == 0 for p in picks) / len(picks) > 0.85  # the best arm, by Thompson sampling


def test_after_the_learning_phase_it_is_plain_thompson_sampling():
    rng = np.random.default_rng(9)
    state = strong_state()  # every arm has 5000 showings
    picks = [tuple(sorted(make_policy("thompson").select(state, 2, rng))) for _ in range(500)]
    assert sum(p == (0, 1) for p in picks) / len(picks) > 0.85


def test_learning_phase_respects_dismissals_and_pauses():
    rng = np.random.default_rng(10)
    state = strong_state()
    state.served[2] = state.served[3] = state.impressions[2] = state.impressions[3] = 0
    state.active[3] = False
    for _ in range(50):
        picks = make_policy("thompson").select(state, 2, rng, exclude={2})
        assert 2 not in picks and 3 not in picks


def test_a_good_arm_with_an_unlucky_start_still_gets_its_ten_showings():
    """The live case that prompted the learning phase: the best ad got no clicks early on."""
    rng = np.random.default_rng(11)
    state = ArmState(3)  # default prior, mean 5%
    state.record([0] * 8, [0] * 8)  # the best arm: 0 clicks in 8
    state.record([1] * 400, [1] * 28 + [0] * 372)
    state.record([2] * 400, [1] * 24 + [0] * 376)
    plain = sum(0 in make_policy("thompson", min_showings=0).select(state, 1, rng) for _ in range(1000))
    learning = sum(0 in make_policy("thompson").select(state, 1, rng) for _ in range(1000))
    assert plain < 200 and learning == 1000


def test_served_count_survives_a_round_trip():
    state = strong_state()
    state.served[:] = 7
    assert ArmState.from_dict(state.to_dict()).served.tolist() == [7] * 5
