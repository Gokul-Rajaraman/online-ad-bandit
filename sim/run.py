"""Run the offline experiments in parallel and save the results.

    python -m sim.run                 # everything, 50 seeds
    python -m sim.run --seeds 10      # quicker
    python -m sim.run --only compare  # one experiment

Results go to sim/results/<experiment>.npz, which sim.plot turns into figures and a summary table.
"""

from __future__ import annotations

import argparse
import dataclasses
import os
import time

# One BLAS thread per worker process. Each run is single-threaded anyway, and on Windows a full-size
# thread pool in every worker can exhaust memory while the processes start.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from adbandit import BetaPrior, load_scenario, make_policy
from adbandit.simulate import SimConfig, simulate

RESULTS = Path(__file__).parent / "results"

# experiment name -> list of (label, scenario, policy name, policy kwargs, config kwargs)
EXPERIMENTS = {
    "compare": [
        ("Thompson", "default", "thompson", {}, {}),
        ("Discounted Thompson", "default", "thompson_discounted", {"half_life": 1800}, {}),
        ("Epsilon-greedy", "default", "epsilon_greedy", {}, {}),
        ("UCB1", "default", "ucb1", {}, {}),
        ("Uniform (A/B test)", "default", "uniform", {}, {}),
    ],
    "prior": [
        ("Beta(0.5, 9.5) prior", "default", "thompson", {}, {}),
        ("Beta(1, 1) prior", "default", "thompson", {}, {"prior": BetaPrior(1, 1)}),
    ],
    "drift": [
        ("Thompson", "drift", "thompson", {}, {}),
        ("Discounted Thompson", "drift", "thompson_discounted", {"half_life": 1800}, {}),
    ],
}


def _run_one(job):
    label, scenario_name, policy_name, policy_kwargs, config_kwargs, seed = job
    scenario = load_scenario(scenario_name)
    config = dataclasses.replace(SimConfig(), **config_kwargs)
    r = simulate(scenario, make_policy(policy_name, **policy_kwargs), seed=seed, config=config)
    return label, seed, {
        "times": r.times,
        "regret": r.regret,
        "pageviews": r.pageviews,
        "traffic": r.traffic,
        "means": r.means,
        "p_best": r.p_best,
        "value_remaining": r.value_remaining,
        "conclusive_at": np.nan if r.conclusive_at is None else r.conclusive_at,
        "conclusive_correct": np.nan if r.conclusive_correct is None else float(r.conclusive_correct),
        "conclusive_leader": -1 if r.conclusive_leader is None else r.conclusive_leader,
        "paused_at": np.array([r.paused.get(a, np.nan) for a in range(scenario.n_arms)]),
        "alpha": np.asarray(r.final_state["prior"][0]) + np.asarray(r.final_state["successes"]),
        "beta": np.asarray(r.final_state["prior"][1]) + np.asarray(r.final_state["failures"]),
        "impressions": np.asarray(r.final_state["impressions"]),
        "clicks_counted": r.clicks_counted,
        "clicks_late": r.clicks_late,
        "dismissals": r.dismissals,
        "position_impressions": r.position_impressions,
        "position_clicks": r.position_clicks,
        "bot_bias_mean": r.bot_bias_mean,
        "click_delays": r.click_delays[:5000],
    }


def run_experiment(name: str, seeds: int, workers: int) -> Path:
    specs = EXPERIMENTS[name]
    jobs = [(*spec, seed) for spec in specs for seed in range(seeds)]
    collected: dict[str, list[dict]] = {spec[0]: [None] * seeds for spec in specs}
    start = time.perf_counter()
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for done, (label, seed, data) in enumerate(pool.map(_run_one, jobs, chunksize=1), 1):
            collected[label][seed] = data
            if done % max(1, len(jobs) // 10) == 0:
                print(f"  {name}: {done}/{len(jobs)} runs ({time.perf_counter() - start:.0f}s)")

    arrays = {}
    for label, runs in collected.items():
        for key in runs[0]:
            values = [run[key] for run in runs]
            if key == "click_delays":
                arrays[f"{label}|{key}"] = np.concatenate(values)
            else:
                arrays[f"{label}|{key}"] = np.stack([np.asarray(v) for v in values])
    arrays["labels"] = np.array(list(collected))
    arrays["scenario"] = np.array(specs[0][1])
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / f"{name}.npz"
    np.savez_compressed(path, **arrays)
    print(f"  {name}: saved {path} in {time.perf_counter() - start:.0f}s")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=50)
    parser.add_argument("--only", choices=sorted(EXPERIMENTS), action="append")
    parser.add_argument("--workers", type=int, default=min(8, max(1, (os.cpu_count() or 2) - 2)))
    args = parser.parse_args()
    for name in args.only or EXPERIMENTS:
        print(f"{name}: {len(EXPERIMENTS[name])} configurations x {args.seeds} seeds")
        run_experiment(name, args.seeds, args.workers)


if __name__ == "__main__":
    main()
