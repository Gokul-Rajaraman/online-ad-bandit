import dataclasses

import numpy as np
import pytest

from adbandit import load_scenario, make_policy
from adbandit.simulate import simulate


@pytest.fixture(scope="module")
def short_scenario():
    return dataclasses.replace(load_scenario("default"), duration=1200.0)


@pytest.fixture(scope="module")
def runs(short_scenario):
    return {name: simulate(short_scenario, make_policy(name), seed=7) for name in ("thompson", "uniform")}


def test_same_seed_gives_same_result(short_scenario, runs):
    again = simulate(short_scenario, make_policy("thompson"), seed=7)
    assert np.array_equal(again.regret, runs["thompson"].regret)
    assert np.array_equal(again.traffic, runs["thompson"].traffic)


def test_policies_see_the_same_traffic(runs):
    assert np.array_equal(runs["thompson"].pageviews, runs["uniform"].pageviews)


def test_every_page_view_shows_two_ads(runs):
    for r in runs.values():
        assert r.traffic.sum() == 2 * r.pageviews[-1]


def test_clicks_reach_the_posterior_immediately(runs):
    for r in runs.values():
        # Every counted click is already in the posterior, even if its window was still open at the end
        assert sum(r.final_state["clicks"]) == r.clicks_counted
        # Impressions still inside their window at the end haven't been counted as failures yet
        unresolved = 2 * r.pageviews[-1] - sum(r.final_state["impressions"])
        assert 0 <= unresolved < 2000


def test_thompson_beats_uniform_on_regret(runs):
    assert runs["thompson"].regret[-1] < 0.5 * runs["uniform"].regret[-1]


def test_guardrail_pauses_only_the_flashing_ads_under_uniform(runs):
    # Each bot dismisses its own worst arm; with per-bot noise that's one of the two neon-flash arms
    assert set(runs["uniform"].paused) <= {3, 7}
    assert runs["uniform"].paused


def test_no_late_clicks_when_the_window_matches_the_rotation(runs):
    for r in runs.values():
        assert r.clicks_late == 0
        assert r.click_delays.max() <= 15.0
