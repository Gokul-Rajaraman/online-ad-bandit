"""Turn saved simulation results into README figures and a summary table.

    python -m sim.plot

Reads sim/results/*.npz, writes docs/figures/*.png and sim/results/summary.md.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from adbandit import load_scenario
from adbandit.simulate import SimConfig

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "sim" / "results"
FIGURES = ROOT / "docs" / "figures"
WINDOW = SimConfig().window

# Categorical slots in fixed order (validated reference palette), plus neutral inks.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"

STYLES = ["Classic fade", "Classic static", "Neon fade", "Neon flash"]
SHORT = [f"{t}\n{s}" for t in ("Worn", "Shoe") for s in ("fade", "static", "neon fade", "neon flash")]

plt.rcParams.update({
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "axes.edgecolor": "#bdbdbd",
    "axes.labelcolor": TEXT_2,
    "axes.titlecolor": TEXT,
    "axes.titlesize": 12,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "xtick.color": TEXT_2,
    "ytick.color": TEXT_2,
    "font.size": 10,
    "legend.frameon": False,
    "legend.labelcolor": TEXT,
    "lines.linewidth": 2,
    "savefig.dpi": 160,
    "savefig.bbox": "tight",
})


def load(name: str):
    data = np.load(RESULTS / f"{name}.npz")
    return data, [str(x) for x in data["labels"]]


def get(data, label, key):
    return data[f"{label}|{key}"]


def note(fig, text, y=-0.02):
    fig.text(0.01, y, text, color=TEXT_2, fontsize=8.5, ha="left", va="top", wrap=True)


def band_plot(ax, minutes, runs, color, label):
    ax.plot(minutes, runs.mean(axis=0), color=color, label=label)
    lo, hi = np.percentile(runs, [10, 90], axis=0)
    ax.fill_between(minutes, lo, hi, color=color, alpha=0.15, linewidth=0)


def rolling_share(traffic, arms, window):
    """Share of impressions going to `arms` over a rolling window of snapshots, one row per seed."""
    kernel = np.ones(window)
    smooth = lambda x: np.convolve(x, kernel, "valid")  # noqa: E731
    on = np.apply_along_axis(smooth, 1, traffic[:, :, arms].sum(axis=2))
    total = np.apply_along_axis(smooth, 1, traffic.sum(axis=2))
    return on / np.maximum(total, 1)


def fmt_minutes(seconds):
    return "–" if np.isnan(seconds) else f"{seconds / 60:.1f} min"


def pct(x):
    return f"{100 * x:.1f}%"


def figure_compare(lines: list[str]) -> None:
    data, labels = load("compare")
    scenario = load_scenario(str(data["scenario"]))
    ctrs = np.array(scenario.ctrs)
    n_arms = len(ctrs)
    n_seeds = get(data, labels[0], "regret").shape[0]
    minutes = get(data, labels[0], "times")[0] / 60

    # Regret
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for color, label in zip(SERIES, labels):
        band_plot(ax, minutes, get(data, label, "regret"), color, label)
    ax.set_title("Cumulative regret over one simulated hour")
    ax.set_xlabel("Experiment time (minutes)")
    ax.set_ylabel("Expected clicks lost")
    ax.set_xlim(0, minutes[-1])
    ax.set_ylim(bottom=0)
    ax.legend(loc="upper left")
    note(fig, f"Mean of {n_seeds} seeds; shaded band is the 10th–90th percentile. Regret is the clicks the best pair "
              "of ads would have earned minus the clicks expected from the ads actually shown.")
    fig.savefig(FIGURES / "regret.png")
    plt.close(fig)

    # Exposure to below-median ads
    below = np.flatnonzero(ctrs < np.median(ctrs))
    window = 6  # 6 snapshots of 10 s = one minute
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for color, label in zip(SERIES, labels):
        share = rolling_share(get(data, label, "traffic"), below, window)
        ax.plot(minutes[window - 1:], 100 * share.mean(axis=0), color=color, label=label)
    ax.set_title("Impressions spent on below-median ads")
    ax.set_xlabel("Experiment time (minutes)")
    ax.set_ylabel("Share of impressions (%)")
    ax.set_xlim(0, minutes[-1])
    ax.set_ylim(0, 60)
    ax.legend(loc="upper right")
    names = ", ".join(f"{SHORT[a].replace(chr(10), ' ')} ({pct(ctrs[a])})" for a in below)
    note(fig, f"Below-median ads: {names}. One-minute rolling share, mean of {n_seeds} seeds.")
    fig.savefig(FIGURES / "exposure.png")
    plt.close(fig)

    # Where each policy spent its impressions
    order = np.argsort(-ctrs)
    fig, axes = plt.subplots(1, len(labels), figsize=(15, 3.6), sharey=True)
    y = np.arange(n_arms)
    names = [f"{SHORT[a].replace(chr(10), ' · ')}  ({pct(ctrs[a])})" for a in order]
    for ax, label in zip(axes, labels):
        traffic = get(data, label, "traffic").sum(axis=1)
        share = 100 * (traffic / traffic.sum(axis=1, keepdims=True)).mean(axis=0)
        ax.barh(y, share[order], color=SERIES[0], height=0.7)
        ax.set_title(label, fontsize=10)
        ax.grid(axis="x", color=GRID)
        ax.grid(axis="y", visible=False)
        ax.set_xlim(0, 55)
        ax.set_xlabel("Share of impressions (%)")
    axes[0].set_yticks(y, names)
    axes[0].invert_yaxis()
    fig.suptitle("Where each policy spent its impressions", x=0.01, ha="left", fontweight="bold", color=TEXT, y=1.03)
    note(fig, f"Ads sorted from best to worst, true CTR in brackets. Mean of {n_seeds} seeds.", y=-0.06)
    fig.savefig(FIGURES / "allocation.png")
    plt.close(fig)

    # Summary table
    uniform = get(data, labels[-1], "regret")[:, -1].mean()
    flash = [a for a in range(n_arms) if "flash" in SHORT[a]]
    lines += [
        f"## Policy comparison ({scenario.name} scenario, {n_seeds} seeds, 60 simulated minutes)",
        "",
        "True CTRs: " + ", ".join(f"{SHORT[a].replace(chr(10), ' ')} {pct(ctrs[a])}" for a in range(n_arms)) + ".",
        "",
        "| Policy | Regret at 60 min | vs. uniform | Impressions on below-median ads | Conclusive (runs) "
        "| Median time to conclusive | Wrong pick | Runs where a neon-flash ad was paused |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for label in labels:
        regret = get(data, label, "regret")[:, -1]
        traffic = get(data, label, "traffic").sum(axis=1)
        below_share = traffic[:, below].sum(axis=1) / traffic.sum(axis=1)
        at = get(data, label, "conclusive_at")
        correct = get(data, label, "conclusive_correct")
        done = ~np.isnan(at)
        wrong = int((correct[done] == 0).sum())
        paused_at = get(data, label, "paused_at")
        paused_flash = (~np.isnan(paused_at[:, flash])).any(axis=1).sum()
        paused_other = (~np.isnan(np.delete(paused_at, flash, axis=1))).any(axis=1).sum()
        paused_note = f"{paused_flash}/{n_seeds}" + (f" (other ads paused in {paused_other})" if paused_other else "")
        median_at = np.median(at[done]) if done.any() else np.nan
        lines.append(
            f"| {label} | {regret.mean():.0f} ± {regret.std():.0f} | {100 * regret.mean() / uniform:.0f}% "
            f"| {100 * below_share.mean():.1f}% | {done.sum()}/{n_seeds} | {fmt_minutes(median_at)} "
            f"| {wrong}/{done.sum()} | {paused_note} |"
        )

    # Attribution and position bias, pooled over every policy
    counted = sum(get(data, l, "clicks_counted").sum() for l in labels)
    late = sum(get(data, l, "clicks_late").sum() for l in labels)
    imps = sum(get(data, l, "position_impressions").sum(axis=(0, 2)) for l in labels)
    clicks = sum(get(data, l, "position_clicks").sum(axis=(0, 2)) for l in labels)
    ctr_left, ctr_right = clicks / imps
    b = np.mean([get(data, l, "bot_bias_mean").mean() for l in labels])
    lines += [
        "",
        f"- Clicks after the {WINDOW:.0f} s window: {late} of {counted + late}.",
        f"- Measured CTR left / right: {100 * ctr_left:.2f}% / {100 * ctr_right:.2f}%, a ratio of "
        f"{ctr_left / ctr_right:.2f}. The bots' mean bias b = {b:.3f} implies (1 + b) / (1 − b) = {(1 + b) / (1 - b):.2f}.",
        "",
    ]

    # Click-delay histogram
    delays = np.concatenate([get(data, l, "click_delays") for l in labels])
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.hist(delays, bins=np.arange(0, WINDOW + 2, 1), color=SERIES[0], rwidth=0.85)
    ax.axvline(WINDOW, color=TEXT, linewidth=1.2, linestyle="--")
    ax.text(WINDOW - 0.3, ax.get_ylim()[1] * 0.9, f"ad rotates and the\n{WINDOW:.0f} s window closes",
            color=TEXT, fontsize=9, ha="right")
    ax.set_title("Time from ad shown to click")
    ax.set_xlabel("Seconds after the ad was served")
    ax.set_ylabel("Clicks")
    ax.set_xlim(0, WINDOW + 1)
    note(fig, "Bots decide to click with a lognormal delay (median 3 s). A click that would come after the ad "
              f"rotates away never happens, which removes about 2% of intended clicks. Sample from the policy comparison.")
    fig.savefig(FIGURES / "click_delay.png")
    plt.close(fig)

    figure_photo_type(data, labels, scenario, lines)


def figure_photo_type(data, labels, scenario, lines) -> None:
    """Do bots prefer photos of the shoe being worn? Compare worn vs shoe-only within each banner style."""
    ctrs = np.array(scenario.ctrs)
    rng = np.random.default_rng(0)
    worn, shoe = np.arange(4), np.arange(4) + 4
    picked = [labels[0], labels[-1]]  # Thompson and uniform

    fig, axes = plt.subplots(1, 2, figsize=(12, 4), sharey=True)
    x = np.arange(4)
    for ax, label in zip(axes, picked):
        alpha, beta = get(data, label, "alpha"), get(data, label, "beta")
        means = alpha / (alpha + beta)
        for offset, arms, color, name in ((-0.12, worn, SERIES[0], "Worn on feet"),
                                          (0.12, shoe, SERIES[1], "Shoe only")):
            med = np.median(means[:, arms], axis=0)
            lo, hi = np.percentile(means[:, arms], [10, 90], axis=0)
            ax.errorbar(x + offset, 100 * med, yerr=100 * np.vstack([med - lo, hi - med]), fmt="o", color=color,
                        markersize=8, elinewidth=2, capsize=0, label=f"{name}: estimate")
            ax.scatter(x + offset, 100 * ctrs[arms], marker="_", s=260, color=TEXT, linewidths=2,
                       label="True CTR" if name == "Worn on feet" else None, zorder=3)
        ax.set_xticks(x, STYLES)
        ax.set_title(label)
        ax.set_ylim(bottom=0)
    axes[0].set_ylabel("CTR (%)")
    axes[0].legend(loc="upper right")
    note(fig, "Dots: median across seeds of each arm's posterior mean CTR after one hour; bars: 10th–90th percentile "
              "across seeds. Black ticks: the true CTR. Thompson sampling gives the weak arms little traffic, so their "
              "estimates are wider.")
    fig.savefig(FIGURES / "photo_type.png")
    plt.close(fig)

    lines += [
        "## Worn on feet vs. shoe only",
        "",
        "Probability that the worn photo has the higher CTR, within each banner style, from the final posterior. "
        "Median across seeds.",
        "",
        "| Policy | " + " | ".join(STYLES) + " | All styles (average lift) |",
        "|---|---|---|---|---|---|",
    ]
    for label in labels:
        alpha, beta = get(data, label, "alpha"), get(data, label, "beta")
        per_style, overall = [], []
        for seed in range(alpha.shape[0]):
            draws = rng.beta(alpha[seed], beta[seed], size=(4000, len(ctrs)))
            diff = draws[:, worn] - draws[:, shoe]
            per_style.append((diff > 0).mean(axis=0))
            overall.append((diff.mean(axis=1) > 0).mean())
        per_style = np.median(per_style, axis=0)
        lines.append(f"| {label} | " + " | ".join(f"{p:.2f}" for p in per_style) + f" | {np.median(overall):.2f} |")
    lines += ["", "True CTRs: worn " + ", ".join(pct(c) for c in ctrs[worn]) + "; shoe only "
              + ", ".join(pct(c) for c in ctrs[shoe]) + ".", ""]


def figure_prior(lines: list[str]) -> None:
    data, labels = load("prior")
    n_seeds = get(data, labels[0], "regret").shape[0]
    minutes = get(data, labels[0], "times")[0] / 60
    fig, ax = plt.subplots(figsize=(8, 4))
    for color, label in zip(SERIES, labels):
        band_plot(ax, minutes, get(data, label, "regret"), color, label)
    ax.set_title("Thompson sampling with two different priors")
    ax.set_xlabel("Experiment time (minutes)")
    ax.set_ylabel("Expected clicks lost")
    ax.set_xlim(0, minutes[-1])
    ax.set_ylim(bottom=0)
    ax.legend(loc="upper left")
    note(fig, f"Mean of {n_seeds} seeds; band is the 10th–90th percentile.")
    fig.savefig(FIGURES / "prior.png")
    plt.close(fig)

    marks = (1, 5, 15, 60)
    lines += [
        f"## Prior ablation ({n_seeds} seeds)",
        "",
        "| Prior | " + " | ".join(f"Regret at {m} min" for m in marks) + " |",
        "|---|" + "---|" * len(marks),
    ]
    for label in labels:
        r = get(data, label, "regret").mean(axis=0)
        cells = [f"{r[min(int(np.searchsorted(minutes, m)), len(r) - 1)]:.1f}" for m in marks]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    lines.append("")


def figure_drift(lines: list[str]) -> None:
    data, labels = load("drift")
    scenario = load_scenario(str(data["scenario"]))
    drift = scenario.drifts[0]
    name = SHORT[drift.arm].replace("\n", " ")
    n_seeds = get(data, labels[0], "regret").shape[0]
    minutes = get(data, labels[0], "times")[0] / 60
    window = 6
    old = scenario.ctrs[drift.arm]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12, 4))
    for color, label in zip(SERIES, labels):
        share = rolling_share(get(data, label, "traffic"), [drift.arm], window)
        ax1.plot(minutes[window - 1:], 100 * share.mean(axis=0), color=color, label=label)
        band_plot(ax2, minutes, get(data, label, "regret"), color, label)
    for ax in (ax1, ax2):
        ax.axvline(drift.at / 60, color=TEXT_2, linewidth=1, linestyle="--")
        ax.set_xlabel("Experiment time (minutes)")
        ax.set_xlim(0, minutes[-1])
    ax1.text(drift.at / 60 + 1, 92, f"{name}: {pct(old)} → {pct(drift.ctr)} CTR", color=TEXT_2, fontsize=9)
    ax1.set_ylim(0, 100)
    ax1.set_title(f"Share of impressions on the {name} ad")
    ax1.set_ylabel("Share of impressions (%)")
    ax1.legend(loc="upper left")
    ax2.set_title("Cumulative regret")
    ax2.set_ylabel("Expected clicks lost")
    ax2.set_ylim(bottom=0)
    note(fig, f"The {name} ad becomes the best ad halfway through. Mean of {n_seeds} seeds; regret band is the "
              "10th–90th percentile. Discounted Thompson sampling uses a 30-minute half-life.")
    fig.savefig(FIGURES / "drift.png")
    plt.close(fig)

    half = int(np.searchsorted(minutes, drift.at / 60))
    lines += [
        f"## Drift ({n_seeds} seeds): {name} goes from {pct(old)} to {pct(drift.ctr)} at {drift.at / 60:.0f} min",
        "",
        "| Policy | Regret before drift | Regret after drift | Share on the drifted ad, last 10 min |",
        "|---|---|---|---|",
    ]
    for label in labels:
        r = get(data, label, "regret")
        traffic = get(data, label, "traffic")[:, -60:, :].sum(axis=1)
        share = traffic[:, drift.arm] / traffic.sum(axis=1)
        lines.append(
            f"| {label} | {r[:, half].mean():.0f} | {(r[:, -1] - r[:, half]).mean():.0f} | {100 * share.mean():.0f}% |"
        )
    lines.append("")


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    lines = ["# Offline simulation results", "", "Generated by `python -m sim.plot` from `python -m sim.run`.", ""]
    for name, fn in (("compare", figure_compare), ("prior", figure_prior), ("drift", figure_drift)):
        if (RESULTS / f"{name}.npz").exists():
            fn(lines)
            print(f"plotted {name}")
        else:
            print(f"skipped {name}: run `python -m sim.run --only {name}` first")
    (RESULTS / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    print((RESULTS / "summary.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
