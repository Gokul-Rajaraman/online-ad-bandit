import numpy as np
import pytest

from adbandit.bots import Bot, new_bot
from adbandit.scenarios import Scenario, load_scenario


def plain_bot(bias: float = 0.2) -> Bot:
    return Bot(user_id="b", logit_offsets=np.zeros(8), bias=bias)


def test_left_slot_gets_more_clicks_and_positions_average_out():
    scenario = load_scenario("default")
    pop = scenario.ctrs_at(0)
    bot = plain_bot(0.2)
    left = bot.click_prob(pop, 0, "left")
    right = bot.click_prob(pop, 0, "right")
    assert left > right
    assert (left + right) / 2 == pytest.approx(pop[0])


def test_clicks_happen_only_while_the_ad_is_on_screen():
    scenario = Scenario(name="t", ctrs=(1.0, 1.0), delay_median=3.0, delay_sigma=0.8, rotation_seconds=15.0)
    bot = Bot(user_id="b", logit_offsets=np.zeros(2), bias=0.0)
    rng = np.random.default_rng(0)
    trials = 4000
    delays = [
        r.delay
        for _ in range(trials)
        for r in bot.react([0, 1], ["left", "right"], np.array([0.999, 0.999]), scenario, rng)
    ]
    assert max(delays) <= 15.0
    # About 2% of intended clicks would land after the 15 s rotation and are lost
    assert len(delays) / (2 * trials) == pytest.approx(0.978, abs=0.01)
    assert 2.5 < np.median(delays) < 3.2


def test_bots_dismiss_only_their_bottom_arm():
    scenario = load_scenario("default")
    pop = scenario.ctrs_at(0)
    bot = plain_bot(0.0)
    rng = np.random.default_rng(1)
    worst = int(np.argmin(pop))
    dismissed = {0: 0, worst: 0}
    for _ in range(4000):
        for r in bot.react([0, worst], ["left", "right"], pop, scenario, rng):
            if r.kind == "dismiss":
                dismissed[[0, worst][r.slot]] += 1
    assert dismissed[0] == 0
    # The worst arm is dismissed with p = 0.25 whenever it isn't clicked
    assert dismissed[worst] / 4000 == pytest.approx(0.25 * (1 - pop[worst]), abs=0.02)


def test_new_bot_bias_is_clipped():
    scenario = Scenario(name="t", ctrs=(0.05,) * 3, bias_mean=0.5, bias_sd=0.5, bias_max=0.4)
    rng = np.random.default_rng(2)
    biases = [new_bot(str(i), scenario, rng).bias for i in range(500)]
    assert min(biases) >= 0 and max(biases) <= 0.4


def test_drift_changes_ground_truth_at_the_scheduled_time():
    scenario = load_scenario("drift")
    assert scenario.ctrs_at(3599)[5] == pytest.approx(0.042)
    assert scenario.ctrs_at(3600)[5] == pytest.approx(0.075)
    assert int(np.argmax(scenario.ctrs_at(3600))) == 5


def test_worn_photos_beat_shoe_only_in_every_style():
    ctrs = np.array(load_scenario("default").ctrs)
    assert np.all(ctrs[:4] > ctrs[4:])
    # and styles are ordered: classic fade > classic static > neon fade > neon flash
    assert np.all(np.diff(ctrs[:4]) < 0) and np.all(np.diff(ctrs[4:]) < 0)
