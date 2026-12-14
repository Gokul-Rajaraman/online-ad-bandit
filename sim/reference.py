"""Save one offline Thompson run in the same shape as /api/stats?figures=1.

    python -m sim.reference

The stats page falls back to web/data/reference.json when the server can't be reached (the free VM
is down, or someone opened the page from GitHub Pages without a backend). It is one seeded run of
the default scenario, so the file is the same every time it's built.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from adbandit import ArmState, StoppingRule, figures, load_scenario, make_policy
from adbandit.simulate import SimConfig, simulate

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "data" / "reference.json"
SCENARIO = "default"
SEED = 0


def _catalog() -> list[dict]:
    arms = json.loads((ROOT / "ads" / "catalog.json").read_text(encoding="utf-8"))["arms"]
    out = []
    for a in sorted(arms, key=lambda a: a["id"]):
        photo = "Worn" if a["photo_type"] == "wearing" else "Shoe only"
        out.append({**a, "short_label": f"{photo} · {a['style'].replace('_', ' ')}"})
    return out


def build() -> dict:
    scenario = load_scenario(SCENARIO)
    result = simulate(scenario, make_policy("thompson"), seed=SEED)
    state = ArmState.from_dict(result.final_state)
    rng = np.random.default_rng(SEED)
    stop = StoppingRule().evaluate(state, rng)
    lo, hi = state.credible_interval()
    mean = state.mean()
    catalog = _catalog()

    arms = []
    for a in catalog:
        i = a["id"]
        n = int(state.impressions[i])
        arms.append(
            {
                "arm": i,
                "label": a["label"],
                "short_label": a["short_label"],
                "photo_type": a["photo_type"],
                "style": a["style"],
                "status": "active" if state.active[i] else "paused",
                "served": n,
                "impressions": n,
                "clicks": int(state.clicks[i]),
                "dismissals": int(state.dismissals[i]),
                "ctr": float(state.clicks[i] / n) if n else None,
                "dismiss_rate": float(state.dismissals[i] / n) if n else None,
                "posterior_mean": float(mean[i]),
                "ci95": [float(lo[i]), float(hi[i])],
                "alpha": float(state.alpha[i]),
                "beta": float(state.beta[i]),
                "p_best": float(stop.p_best[i]),
            }
        )

    photo_types = [a["photo_type"] for a in catalog]
    styles = [a["style"] for a in catalog]
    labels = [a["short_label"] for a in catalog]
    minutes = [round(float(t) / 60, 3) for t in result.times]

    # Uniform regret over the same page views, so both lines face the same traffic.
    pageviews = np.diff(np.concatenate([[0.0], result.pageviews]))
    uniform = np.cumsum(
        [
            figures.uniform_regret_increment(pv, scenario.ctrs_at(t), k=2)
            for pv, t in zip(pageviews, result.times)
        ]
    )

    pos_n = result.position_impressions.sum(axis=1).tolist()
    pos_c = result.position_clicks.sum(axis=1).tolist()
    b = result.bot_bias_mean
    alpha, beta = state.alpha, state.beta
    active = state.active.tolist()

    impressions = int(state.impressions.sum())
    clicks = int(state.clicks.sum())
    return {
        "experiment": 0,
        "reference": True,
        "arms": arms,
        "leader": int(stop.leader),
        "value_remaining_95": float(stop.value_remaining_95),
        "conclusive": bool(stop.conclusive),
        "conclusive_reason": stop.reason,
        "pending": 0,
        "paused_windows": 0,
        "impressions": impressions,
        "clicks": clicks,
        "dismissals": int(state.dismissals.sum()),
        "experiment_info": {
            "id": 0,
            "name": f"Saved offline run ({SCENARIO} scenario, seed {SEED})",
            "kind": "bots",
            "scenario": SCENARIO,
            "status": "reference",
            "created_at": None,
            "concluded_at": None,
            "conclusive_after_minutes": (
                round(result.conclusive_at / 60, 1) if result.conclusive_at is not None else None
            ),
            "conclusive_leader": result.conclusive_leader,
            "duration_minutes": round(scenario.duration / 60),
        },
        "visitors": {
            "humans": {"impressions": 0, "clicks": 0},
            "bots": {"impressions": impressions, "clicks": clicks},
        },
        "worn_better": figures.p_worn_better(alpha, beta, photo_types, styles, rng),
        "pauses": [
            {
                "arm": arm,
                "paused_at_minutes": at / 60,
                "impressions": int(state.impressions[arm]),
                "dismissals": int(state.dismissals[arm]),
            }
            for arm, at in sorted(result.paused.items(), key=lambda kv: kv[1])
        ],
        "health": None,
        "bots": {"running": False},
        "figures": {
            "posteriors": figures.posteriors(alpha, beta, photo_types, styles, active),
            "traffic": figures.traffic(minutes, result.traffic, labels, x_title="Minutes"),
            "regret": figures.regret(minutes, result.regret.tolist(), uniform.tolist(), x_title="Minutes"),
            "worn_vs_shoe": figures.worn_vs_shoe(alpha, beta, photo_types, styles, rng),
            "position": figures.position(pos_n, pos_c, (1 + b) / (1 - b)),
            "click_delay": figures.click_delay(result.click_delays, result.clicks_late, SimConfig().window),
        },
    }


def main() -> None:
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    info = data["experiment_info"]
    print(
        f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KiB): "
        f"{data['impressions']:,} impressions, leader arm {data['leader']}, "
        f"conclusive after {info['conclusive_after_minutes']} min"
    )


if __name__ == "__main__":
    main()
