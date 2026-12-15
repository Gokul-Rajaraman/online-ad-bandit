"""Beta-Bernoulli posteriors over each arm's click-through rate."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.special import betaincinv


@dataclass(frozen=True)
class BetaPrior:
    """Prior pseudo-counts. The default has mean 5% and is worth 10 impressions."""

    alpha: float = 0.5
    beta: float = 9.5


class ArmState:
    """Evidence for every arm in one policy bucket.

    `successes` and `failures` feed the posterior and may be discounted over time.
    `impressions`, `clicks` and `dismissals` are raw counts that are never discounted;
    the guardrail, the stopping rule's minimum and the stats page use those. `impressions` counts
    finished click windows. `served` counts every ad shown, including ones whose window is still
    open; the learning phase uses it so that a burst of requests doesn't all go to the same new ad.
    """

    def __init__(self, n_arms: int, prior: BetaPrior = BetaPrior()):
        self.prior = prior
        self.successes = np.zeros(n_arms)
        self.failures = np.zeros(n_arms)
        self.impressions = np.zeros(n_arms, dtype=np.int64)
        self.served = np.zeros(n_arms, dtype=np.int64)
        self.clicks = np.zeros(n_arms, dtype=np.int64)
        self.dismissals = np.zeros(n_arms, dtype=np.int64)
        self.active = np.ones(n_arms, dtype=bool)

    @property
    def n_arms(self) -> int:
        return len(self.successes)

    @property
    def alpha(self) -> np.ndarray:
        return self.prior.alpha + self.successes

    @property
    def beta(self) -> np.ndarray:
        return self.prior.beta + self.failures

    def record(self, arms, rewards) -> None:
        """Add attributed outcomes: one (arm, reward in {0, 1}) pair per closed impression."""
        arms = np.asarray(arms, dtype=np.int64)
        rewards = np.asarray(rewards, dtype=np.int64)
        if arms.size == 0:
            return
        np.add.at(self.successes, arms, rewards)
        np.add.at(self.failures, arms, 1 - rewards)
        np.add.at(self.impressions, arms, 1)
        np.add.at(self.clicks, arms, rewards)

    def showings(self) -> np.ndarray:
        """Ads shown per arm: the served count, or finished windows if nothing set `served`."""
        return np.maximum(self.served, self.impressions)

    def record_dismissal(self, arm: int) -> None:
        self.dismissals[arm] += 1

    def decay(self, factor: float) -> None:
        """Shrink the evidence toward the prior (discounted Thompson sampling)."""
        self.successes *= factor
        self.failures *= factor

    def mean(self) -> np.ndarray:
        a, b = self.alpha, self.beta
        return a / (a + b)

    def credible_interval(self, level: float = 0.95) -> tuple[np.ndarray, np.ndarray]:
        tail = (1 - level) / 2
        return (
            betaincinv(self.alpha, self.beta, tail),
            betaincinv(self.alpha, self.beta, 1 - tail),
        )

    def to_dict(self) -> dict:
        return {
            "prior": [self.prior.alpha, self.prior.beta],
            "successes": self.successes.tolist(),
            "failures": self.failures.tolist(),
            "impressions": self.impressions.tolist(),
            "served": self.served.tolist(),
            "clicks": self.clicks.tolist(),
            "dismissals": self.dismissals.tolist(),
            "active": self.active.tolist(),
        }

    @classmethod
    def from_dict(cls, data: dict) -> ArmState:
        state = cls(len(data["successes"]), BetaPrior(*data["prior"]))
        state.successes = np.array(data["successes"], dtype=float)
        state.failures = np.array(data["failures"], dtype=float)
        state.impressions = np.array(data["impressions"], dtype=np.int64)
        state.served = np.array(data.get("served", data["impressions"]), dtype=np.int64)
        state.clicks = np.array(data["clicks"], dtype=np.int64)
        state.dismissals = np.array(data["dismissals"], dtype=np.int64)
        state.active = np.array(data["active"], dtype=bool)
        return state


@dataclass(frozen=True)
class BestArmSummary:
    p_best: np.ndarray  # probability that each arm has the highest CTR
    leader: int  # arm with the highest p_best
    value_remaining_95: float  # 95th percentile of (best CTR - leader CTR) / leader CTR


def best_arm_summary(
    alpha: np.ndarray,
    beta: np.ndarray,
    rng: np.random.Generator,
    active: np.ndarray | None = None,
    n_draws: int = 10_000,
) -> BestArmSummary:
    """Monte Carlo estimate of P(best) and potential value remaining, over active arms only."""
    alpha = np.asarray(alpha, dtype=float)
    beta = np.asarray(beta, dtype=float)
    if active is None:
        active = np.ones(len(alpha), dtype=bool)
    idx = np.flatnonzero(active)
    draws = rng.beta(alpha[idx], beta[idx], size=(n_draws, len(idx)))
    winners = np.argmax(draws, axis=1)
    p_active = np.bincount(winners, minlength=len(idx)) / n_draws
    lead_local = int(np.argmax(p_active))
    lead = draws[:, lead_local]
    value_remaining = (draws.max(axis=1) - lead) / lead
    p_best = np.zeros(len(alpha))
    p_best[idx] = p_active
    return BestArmSummary(
        p_best=p_best,
        leader=int(idx[lead_local]),
        value_remaining_95=float(np.quantile(value_remaining, 0.95)),
    )
