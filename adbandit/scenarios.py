"""Ground-truth scenarios for the bots. The bandit never reads these; only bots and the oracle do."""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path

import numpy as np


@dataclass(frozen=True)
class DriftEvent:
    at: float  # experiment time in seconds
    arm: int  # 0-based arm index
    ctr: float  # new population CTR from this time on


@dataclass(frozen=True)
class Scenario:
    name: str
    ctrs: tuple[float, ...]  # population CTR per arm, averaged over positions
    arm_labels: tuple[str, ...] = ()
    note: str = ""  # how the ground truth was chosen, for people reading the file
    duration: float = 3600.0  # seconds of experiment time

    # Per-bot preferences: logit(theta_bot) = logit(theta_pop) + N(0, preference_sd^2)
    preference_sd: float = 0.3

    # Position bias: CTR x (1 + b) on the left, x (1 - b) on the right
    bias_mean: float = 0.12
    bias_sd: float = 0.05
    bias_max: float = 0.4

    # Click delay after the ad is served: lognormal. A click that would come after the ad has
    # rotated off the page never happens.
    delay_median: float = 3.0
    delay_sigma: float = 0.8

    # "Not interested": only for ads in the bot's own bottom fraction, and only if not clicked
    dismiss_bottom_frac: float = 0.10
    dismiss_prob: float = 0.25
    misclick_dismiss_rate: float = 0.0

    # Traffic
    arrival_rate: float = 2.0  # new bots per second
    mean_pageviews: float = 8.0  # ad rotations per session, geometric
    rotation_seconds: float = 15.0  # each pair of ads stays on screen this long, then a new pair is drawn
    return_prob: float = 0.4  # chance a bot comes back for another session
    return_gap_mean: float = 900.0  # mean seconds before it comes back

    drifts: tuple[DriftEvent, ...] = field(default_factory=tuple)

    @property
    def n_arms(self) -> int:
        return len(self.ctrs)

    def label(self, arm: int) -> str:
        return self.arm_labels[arm] if self.arm_labels else f"Arm {arm + 1}"

    def ctrs_at(self, t: float) -> np.ndarray:
        ctrs = np.array(self.ctrs, dtype=float)
        for event in sorted(self.drifts, key=lambda e: e.at):
            if event.at <= t:
                ctrs[event.arm] = event.ctr
        return ctrs

    def best_pair_value(self, t: float, k: int = 2) -> float:
        return float(np.sort(self.ctrs_at(t))[-k:].sum())

    @classmethod
    def from_dict(cls, data: dict) -> Scenario:
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown scenario keys: {sorted(unknown)}")
        data = dict(data)
        data["ctrs"] = tuple(data["ctrs"])
        data["arm_labels"] = tuple(data.get("arm_labels", ()))
        if data["arm_labels"] and len(data["arm_labels"]) != len(data["ctrs"]):
            raise ValueError("arm_labels and ctrs must have the same length")
        data["drifts"] = tuple(DriftEvent(**d) for d in data.get("drifts", ()))
        return cls(**data)


def load_scenario(name_or_path: str) -> Scenario:
    """Load a bundled scenario by name ("default", "demo", "drift") or a JSON file by path."""
    path = Path(name_or_path)
    if path.suffix == ".json" and path.exists():
        text = path.read_text(encoding="utf-8")
    else:
        text = resources.files("adbandit.scenario_data").joinpath(f"{name_or_path}.json").read_text("utf-8")
    return Scenario.from_dict(json.loads(text))
