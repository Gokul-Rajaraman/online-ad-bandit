"""The "not interested" guardrail and the rule that decides when an experiment is conclusive."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.special import betaincc

from adbandit.policies import LEARNING_SHOWINGS
from adbandit.posterior import ArmState, best_arm_summary


@dataclass(frozen=True)
class DismissGuardrail:
    """Pause an arm once we're confident its dismiss rate is above `tau`.

    The dismiss rate gets its own Beta(1, 1) posterior, separate from the CTR posterior.
    """

    tau: float = 0.02
    min_impressions: int = 300
    confidence: float = 0.95

    def prob_above_tau(self, impressions, dismissals) -> np.ndarray:
        n = np.asarray(impressions, dtype=float)
        d = np.minimum(np.asarray(dismissals, dtype=float), n)
        return betaincc(1 + d, 1 + n - d, self.tau)

    def should_pause(self, impressions, dismissals) -> np.ndarray:
        n = np.asarray(impressions)
        return (n >= self.min_impressions) & (
            self.prob_above_tau(impressions, dismissals) >= self.confidence
        )

    def arms_to_pause(self, impressions, dismissals, active, keep_at_least: int = 2) -> list[int]:
        """Active arms to pause now, strongest evidence first.

        Never leaves fewer than `keep_at_least` arms active, so both ad slots can always be filled
        even if visitors dislike everything.
        """
        active = np.asarray(active, dtype=bool)
        flagged = self.should_pause(impressions, dismissals) & active
        budget = max(0, int(active.sum()) - keep_at_least)
        prob = self.prob_above_tau(impressions, dismissals)
        ranked = sorted(np.flatnonzero(flagged), key=lambda a: -prob[a])
        return [int(a) for a in ranked[:budget]]


@dataclass(frozen=True)
class StopCheck:
    conclusive: bool
    leader: int
    p_best: np.ndarray
    value_remaining_95: float
    reason: str  # "p_best", "value_remaining", or "" when not conclusive


@dataclass(frozen=True)
class StoppingRule:
    """Conclusive once the leader has enough data and either P(best) or value remaining is decisive.

    Every active arm also needs `min_arm_impressions` finished windows (the learning phase), so no
    arm is ruled out before it has had a fair test.
    """

    min_leader_impressions: int = 2000
    min_arm_impressions: int = LEARNING_SHOWINGS
    p_best_threshold: float = 0.95
    value_remaining_threshold: float = 0.01
    n_draws: int = 10_000

    def evaluate(self, state: ArmState, rng: np.random.Generator) -> StopCheck:
        summary = best_arm_summary(state.alpha, state.beta, rng, state.active, self.n_draws)
        enough = state.impressions[summary.leader] >= self.min_leader_impressions and bool(
            np.all(state.impressions[state.active] >= self.min_arm_impressions)
        )
        reason = ""
        if enough and summary.p_best[summary.leader] >= self.p_best_threshold:
            reason = "p_best"
        elif enough and summary.value_remaining_95 < self.value_remaining_threshold:
            reason = "value_remaining"
        return StopCheck(
            conclusive=bool(reason),
            leader=summary.leader,
            p_best=summary.p_best,
            value_remaining_95=summary.value_remaining_95,
            reason=reason,
        )
