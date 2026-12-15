"""Allocation policies. Each picks k distinct arms for one page view.

Policies hold settings but no evidence. All evidence lives in ArmState, so the server can keep it
in Redis and the simulator can keep it in memory without the policies knowing the difference.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable

import numpy as np

from adbandit.posterior import ArmState

# Every ad is shown this many times before Thompson sampling may push it aside.
LEARNING_SHOWINGS = 10


def _candidates(state: ArmState, avoid: Iterable[int]) -> tuple[np.ndarray, np.ndarray]:
    """Active arms, and a mask of the ones to use only as a last resort."""
    cand = np.flatnonzero(state.active)
    avoided = np.isin(cand, list(avoid))
    return cand, avoided


def _top_k(
    candidates: np.ndarray, scores: np.ndarray, k: int, rng: np.random.Generator, avoided: np.ndarray
) -> list[int]:
    """Best k by score, taking avoided arms only if there aren't k others.

    A visitor who has dismissed every kind of ad still gets ads: the ones they dismissed come back,
    best-scoring first, instead of leaving a slot empty.
    """
    # A tiny random jitter breaks ties fairly (all-zero counts, identical UCB scores, and so on).
    jitter = rng.random(len(scores)) * 1e-12
    order = np.lexsort((-(scores + jitter), avoided))  # not-avoided first, then by score
    return [int(a) for a in candidates[order[:k]]]


class Policy(ABC):
    name: str = "policy"

    @abstractmethod
    def select(
        self, state: ArmState, k: int, rng: np.random.Generator, exclude: Iterable[int] = ()
    ) -> list[int]:
        """Return k distinct active arms (fewer only if fewer are active), best first.

        Arms in `exclude` are avoided: they're used only when there aren't k other active arms.
        """

    def on_tick(self, state: ArmState, dt: float) -> None:
        """Called once per worker tick, before new rewards are applied."""


class Thompson(Policy):
    """Multiple-play Thompson sampling: one posterior draw per arm, show the k largest.

    Learning phase: while an active arm has been shown fewer than `min_showings` times, it takes a
    slot first (least shown first), and Thompson sampling fills the rest. Without it, a good arm
    that gets no clicks in its first few showings can be starved: its posterior drops, it is rarely
    drawn again, and it rarely gets the clicks it needs to recover.
    """

    name = "thompson"

    def __init__(self, min_showings: int = LEARNING_SHOWINGS):
        self.min_showings = min_showings

    def select(self, state, k, rng, exclude=()):
        return self.select_with_draws(state, k, rng, exclude)[0]

    def select_with_draws(self, state, k, rng, exclude=()) -> tuple[list[int], np.ndarray]:
        """Like select, and also return each arm's posterior draw (NaN for inactive arms).

        The server logs the draw that chose each ad, which the stats page can use later.
        """
        cand, avoided = _candidates(state, exclude)
        draws = rng.beta(state.alpha[cand], state.beta[cand])
        per_arm = np.full(state.n_arms, np.nan)
        per_arm[cand] = draws

        picks: list[int] = []
        if self.min_showings > 0:
            shown = state.showings()[cand]
            young = (shown < self.min_showings) & ~avoided  # a visitor's dismissed ads are never forced
            if young.any():
                # Least shown first; ties broken at random so no arm is always first.
                order = np.lexsort((rng.random(int(young.sum())), shown[young]))
                picks = [int(a) for a in cand[young][order[:k]]]
        if len(picks) < k:
            rest = ~np.isin(cand, picks)
            picks += _top_k(cand[rest], draws[rest], k - len(picks), rng, avoided[rest])
        return picks, per_arm


class DiscountedThompson(Thompson):
    """Thompson sampling whose evidence halves every `half_life` seconds, for drifting CTRs."""

    name = "thompson_discounted"

    def __init__(self, half_life: float = 1800.0, min_showings: int = LEARNING_SHOWINGS):
        super().__init__(min_showings)
        self.half_life = half_life

    def on_tick(self, state, dt):
        state.decay(0.5 ** (dt / self.half_life))


class Uniform(Policy):
    """A plain A/B/n test: every pair of arms is equally likely."""

    name = "uniform"

    def select(self, state, k, rng, exclude=()):
        cand, avoided = _candidates(state, exclude)
        return _top_k(cand, rng.random(len(cand)), k, rng, avoided)


class EpsilonGreedy(Policy):
    """Show the k arms with the highest posterior mean, or a random pair with probability epsilon."""

    name = "epsilon_greedy"

    def __init__(self, epsilon: float = 0.1):
        self.epsilon = epsilon

    def select(self, state, k, rng, exclude=()):
        cand, avoided = _candidates(state, exclude)
        scores = rng.random(len(cand)) if rng.random() < self.epsilon else state.mean()[cand]
        return _top_k(cand, scores, k, rng, avoided)


class UCB1(Policy):
    """Show the k arms with the highest UCB1 index; unseen arms go first."""

    name = "ucb1"

    def select(self, state, k, rng, exclude=()):
        cand, avoided = _candidates(state, exclude)
        n = state.impressions[cand].astype(float)
        total = max(state.impressions[state.active].sum(), 1)
        with np.errstate(divide="ignore", invalid="ignore"):
            index = state.clicks[cand] / n + np.sqrt(2.0 * np.log(total) / n)
        index[n == 0] = np.inf
        return _top_k(cand, index, k, rng, avoided)


POLICIES: dict[str, type[Policy]] = {
    cls.name: cls for cls in (Thompson, DiscountedThompson, Uniform, EpsilonGreedy, UCB1)
}


def make_policy(name: str, **kwargs) -> Policy:
    try:
        return POLICIES[name](**kwargs)
    except KeyError:
        raise ValueError(f"unknown policy {name!r}; choose from {sorted(POLICIES)}") from None
