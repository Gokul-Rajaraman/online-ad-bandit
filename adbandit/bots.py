"""Simulated visitors. Each bot has its own CTRs and position bias, drawn from a scenario."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.special import expit, logit

from adbandit.scenarios import Scenario


@dataclass(frozen=True)
class Reaction:
    slot: int  # index into the arms shown, 0 or 1
    kind: str  # "click" or "dismiss"
    delay: float  # seconds after the ad was served


@dataclass
class Bot:
    user_id: str
    logit_offsets: np.ndarray
    bias: float
    dismissed: set[int] = field(default_factory=set)

    def ctrs(self, population_ctrs: np.ndarray) -> np.ndarray:
        return expit(logit(population_ctrs) + self.logit_offsets)

    def click_prob(self, population_ctrs: np.ndarray, arm: int, position: str) -> float:
        multiplier = 1 + self.bias if position == "left" else 1 - self.bias
        return float(min(1.0, self.ctrs(population_ctrs)[arm] * multiplier))

    def bottom_arms(self, population_ctrs: np.ndarray, frac: float) -> set[int]:
        """The arms this bot considers genuinely bad: its own bottom `frac`, at least one."""
        theta = self.ctrs(population_ctrs)
        k = max(1, round(frac * len(theta)))
        return {int(a) for a in np.argsort(theta)[:k]}

    def react(
        self,
        arms: list[int],
        positions: list[str],
        population_ctrs: np.ndarray,
        scenario: Scenario,
        rng: np.random.Generator,
    ) -> list[Reaction]:
        """Decide what this bot does with the ads on one page view."""
        reactions = []
        theta = self.ctrs(population_ctrs)
        n_bad = max(1, round(scenario.dismiss_bottom_frac * len(theta)))
        bad = np.argpartition(theta, n_bad - 1)[:n_bad]
        for slot, (arm, position) in enumerate(zip(arms, positions)):
            multiplier = 1 + self.bias if position == "left" else 1 - self.bias
            if rng.random() < min(1.0, theta[arm] * multiplier):
                delay = float(rng.lognormal(np.log(scenario.delay_median), scenario.delay_sigma))
                if delay <= scenario.rotation_seconds:
                    reactions.append(Reaction(slot, "click", delay))
                continue  # a bot that meant to click never dismisses
            dismiss_p = scenario.dismiss_prob if arm in bad else scenario.misclick_dismiss_rate
            if dismiss_p > 0 and rng.random() < dismiss_p:
                reactions.append(Reaction(slot, "dismiss", float(rng.uniform(1.0, scenario.rotation_seconds))))
        return reactions


def new_bot(user_id: str, scenario: Scenario, rng: np.random.Generator) -> Bot:
    offsets = rng.normal(0.0, scenario.preference_sd, size=scenario.n_arms)
    bias = float(np.clip(rng.normal(scenario.bias_mean, scenario.bias_sd), 0.0, scenario.bias_max))
    return Bot(user_id=user_id, logit_offsets=offsets, bias=bias)
