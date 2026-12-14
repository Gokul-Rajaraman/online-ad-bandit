"""Plotly figures for the stats page, built in Python as plain dicts.

Every function takes numbers (numpy arrays or lists) and returns {"data": [...], "layout": {...}},
which the page hands straight to Plotly.react(). Nothing here touches Django, Redis or the network,
so the live server and the offline reference run draw the same charts.

Colors are the dark-mode steps of the project's categorical palette, assigned in a fixed order:
arm i always gets SERIES[i], and the two photo types always get blue (worn) and orange (shoe only).
"""

from __future__ import annotations

import numpy as np
from scipy.special import betaincinv, betaln

SERIES = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"]
TEXT = "#efefef"
MUTED = "#9c9c9c"
GRID = "#333333"
SURFACE = "#222222"

PHOTO_TYPES = ("wearing", "just_shoe")
PHOTO_NAMES = {"wearing": "Worn on feet", "just_shoe": "Shoe only"}
PHOTO_COLORS = {"wearing": SERIES[0], "just_shoe": SERIES[1]}
STYLES = ("classic_fade", "classic_static", "neon_fade", "neon_flash")
STYLE_NAMES = {
    "classic_fade": "Classic fade",
    "classic_static": "Classic static",
    "neon_fade": "Neon fade",
    "neon_flash": "Neon flash",
}


def _axis(**extra) -> dict:
    return {
        "gridcolor": GRID,
        "zerolinecolor": GRID,
        "linecolor": GRID,
        "tickfont": {"color": MUTED},
        "title": {"font": {"color": MUTED}},
        **extra,
    }


def _layout(title: str, height: int = 320, **extra) -> dict:
    layout = {
        "title": {"text": title, "font": {"size": 14, "color": TEXT}, "x": 0, "xanchor": "left"},
        "height": height,
        "paper_bgcolor": SURFACE,
        "plot_bgcolor": SURFACE,
        "font": {"family": "system-ui, -apple-system, Segoe UI, sans-serif", "size": 12, "color": TEXT},
        "margin": {"l": 56, "r": 20, "t": 48, "b": 48},
        "hoverlabel": {"bgcolor": "#111111", "bordercolor": GRID, "font": {"color": TEXT}},
        "legend": {"orientation": "h", "x": 0, "y": -0.22, "font": {"color": TEXT}},
        "showlegend": False,
    }
    layout.update(extra)
    return layout


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i : i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def _floats(values) -> list:
    return [None if not np.isfinite(v) else float(v) for v in np.asarray(values, dtype=float)]


def _arm_grid(photo_types, styles) -> dict:
    """(photo row, style column) -> arm index."""
    return {(PHOTO_TYPES.index(p), STYLES.index(s)): i for i, (p, s) in enumerate(zip(photo_types, styles))}


# --- posterior curves ------------------------------------------------------------------------


def posteriors(alpha, beta, photo_types, styles, active=None) -> dict:
    """Beta posterior density of each arm's CTR, as a 2 x 4 grid: photo type by banner style."""
    alpha, beta = np.asarray(alpha, float), np.asarray(beta, float)
    active = np.ones(len(alpha), bool) if active is None else np.asarray(active, bool)
    x_max = float(max(0.12, 1.1 * betaincinv(alpha, beta, 0.995).max()))
    x = np.linspace(x_max / 400, x_max, 200)
    grid = _arm_grid(photo_types, styles)

    data, annotations, layout_axes = [], [], {}
    gap_x, gap_y = 0.03, 0.12
    width, height = (1 - 3 * gap_x) / 4, (1 - gap_y) / 2
    for (row, col), arm in sorted(grid.items()):
        n = row * 4 + col + 1
        suffix = "" if n == 1 else str(n)
        a, b = alpha[arm], beta[arm]
        density = np.exp((a - 1) * np.log(x) + (b - 1) * np.log1p(-x) - betaln(a, b))
        color = PHOTO_COLORS[PHOTO_TYPES[row]] if active[arm] else MUTED
        mean = a / (a + b)
        data.append(
            {
                "type": "scatter",
                "x": _floats(x),
                "y": _floats(density),
                "xaxis": f"x{suffix}",
                "yaxis": f"y{suffix}",
                "mode": "lines",
                "line": {"color": color, "width": 2, "dash": "solid" if active[arm] else "dot"},
                "fill": "tozeroy",
                "fillcolor": _rgba(color, 0.18),
                "name": f"{PHOTO_NAMES[PHOTO_TYPES[row]]} · {STYLE_NAMES[STYLES[col]]}",
                "hovertemplate": "CTR %{x:.1%}<extra>%{fullData.name}</extra>",
            }
        )
        x0 = col * (width + gap_x)
        y0 = (1 - row) * (height + gap_y)
        layout_axes[f"xaxis{suffix}"] = _axis(
            domain=[x0, x0 + width], range=[0, x_max], tickformat=".0%", nticks=4, anchor=f"y{suffix}"
        )
        layout_axes[f"yaxis{suffix}"] = _axis(
            domain=[y0, y0 + height], showticklabels=False, showgrid=False, anchor=f"x{suffix}", rangemode="tozero"
        )
        label = f"{mean:.1%}" + ("" if active[arm] else " · paused")
        annotations.append(
            {
                "text": label,
                "xref": f"x{suffix} domain",
                "yref": f"y{suffix} domain",
                "x": 0.98,
                "y": 0.95,
                "xanchor": "right",
                "showarrow": False,
                "font": {"size": 11, "color": TEXT},
            }
        )
        if row == 0:
            annotations.append(
                {
                    "text": STYLE_NAMES[STYLES[col]],
                    "xref": "paper",
                    "yref": "paper",
                    "x": x0 + width / 2,
                    "y": 1.02,
                    "yanchor": "bottom",
                    "showarrow": False,
                    "font": {"size": 12, "color": MUTED},
                }
            )
        if col == 0:
            annotations.append(
                {
                    "text": PHOTO_NAMES[PHOTO_TYPES[row]],
                    "xref": "paper",
                    "yref": "paper",
                    "x": -0.01,
                    "y": y0 + height / 2,
                    "xanchor": "right",
                    "showarrow": False,
                    "textangle": -90,
                    "font": {"size": 12, "color": PHOTO_COLORS[PHOTO_TYPES[row]]},
                }
            )
    layout = _layout("Posterior of each ad's click-through rate", height=380, annotations=annotations, **layout_axes)
    layout["margin"] = {"l": 40, "r": 16, "t": 64, "b": 36}
    return {"data": data, "layout": layout}


# --- traffic over time -----------------------------------------------------------------------


def _coarsen(x: list, counts: np.ndarray, max_points: int = 60) -> tuple[list, np.ndarray]:
    """Merge neighboring intervals so the stacked chart isn't made of noisy 10 s slivers."""
    n = len(x)
    if n <= max_points:
        return x, counts
    step = int(np.ceil(n / max_points))
    idx = list(range(0, n, step))
    merged = np.add.reduceat(counts, idx, axis=0)
    return [x[min(i + step - 1, n - 1)] for i in idx], merged


def traffic(x, counts, labels, x_title: str = "") -> dict:
    """Share of impressions each arm got in each interval, stacked to 100%.

    `counts` is (intervals, arms): impressions served during each interval.
    """
    counts = np.asarray(counts, float)
    keep = counts.sum(axis=1) > 0
    x = [v for v, k in zip(list(x), keep) if k]
    x, counts = _coarsen(x, counts[keep])
    data = [
        {
            "type": "scatter",
            "x": x,
            "y": _floats(counts[:, arm]),
            "name": labels[arm],
            "mode": "lines",
            "stackgroup": "share",
            "groupnorm": "percent" if arm == 0 else None,
            "line": {"width": 0.5, "color": SERIES[arm]},
            "fillcolor": _rgba(SERIES[arm], 0.85),
            "hovertemplate": "%{y:.0f}%<extra>%{fullData.name}</extra>",
        }
        for arm in range(counts.shape[1])
    ]
    for trace in data:
        if trace["groupnorm"] is None:
            del trace["groupnorm"]
    layout = _layout(
        "Share of impressions over time",
        height=360,
        showlegend=True,
        xaxis=_axis(title={"text": x_title, "font": {"color": MUTED}}),
        yaxis=_axis(ticksuffix="%", range=[0, 100]),
        hovermode="x unified",
    )
    layout["margin"]["b"] = 96
    layout["legend"]["y"] = -0.3
    return {"data": data, "layout": layout}


# --- regret ----------------------------------------------------------------------------------


def regret(x, thompson, uniform, x_title: str = "") -> dict:
    """Cumulative clicks lost against always showing the best pair, next to an A/B test's."""
    thompson, uniform = _floats(thompson), _floats(uniform)
    x = list(x)
    data = [
        {
            "type": "scatter",
            "x": x,
            "y": uniform,
            "name": "Uniform A/B test (expected)",
            "mode": "lines",
            "line": {"color": MUTED, "width": 2, "dash": "dash"},
            "hovertemplate": "%{y:.1f} clicks<extra>Uniform A/B test</extra>",
        },
        {
            "type": "scatter",
            "x": x,
            "y": thompson,
            "name": "Thompson sampling",
            "mode": "lines",
            "line": {"color": SERIES[0], "width": 2},
            "hovertemplate": "%{y:.1f} clicks<extra>Thompson sampling</extra>",
        },
    ]
    # Name each line at its end when the ends are well apart; otherwise the labels would collide, so
    # fall back to a legend.
    top = max(max(uniform, default=0.0), max(thompson, default=0.0), 1e-9)
    labels_fit = bool(x) and abs(uniform[-1] - thompson[-1]) >= 0.15 * top
    annotations = []
    if labels_fit:
        for trace, color in ((data[0], MUTED), (data[1], SERIES[0])):
            annotations.append(
                {
                    "x": x[-1], "y": trace["y"][-1], "text": trace["name"], "showarrow": False,
                    "xanchor": "right", "yanchor": "bottom", "font": {"size": 11, "color": color},
                }
            )
    layout = _layout(
        "Clicks lost vs. always showing the best pair (bot traffic, scored with the hidden truth)",
        showlegend=not labels_fit,
        annotations=annotations,
        xaxis=_axis(title={"text": x_title, "font": {"color": MUTED}}),
        yaxis=_axis(title={"text": "clicks lost", "font": {"color": MUTED}}, rangemode="tozero"),
        hovermode="x unified",
    )
    return {"data": data, "layout": layout}


# --- worn vs. shoe only ----------------------------------------------------------------------


def p_worn_better(alpha, beta, photo_types, styles, rng, n_draws: int = 20_000) -> dict[str, float]:
    """P(worn CTR > shoe-only CTR) within each banner style, by Monte Carlo."""
    grid = _arm_grid(photo_types, styles)
    out = {}
    for col, style in enumerate(STYLES):
        w, s = grid[(0, col)], grid[(1, col)]
        dw = rng.beta(alpha[w], beta[w], n_draws)
        ds = rng.beta(alpha[s], beta[s], n_draws)
        out[style] = float((dw > ds).mean())
    return out


def worn_vs_shoe(alpha, beta, photo_types, styles, rng) -> dict:
    """Estimated CTR with a 95% interval for each photo type within each banner style."""
    alpha, beta = np.asarray(alpha, float), np.asarray(beta, float)
    grid = _arm_grid(photo_types, styles)
    mean = alpha / (alpha + beta)
    lo, hi = betaincinv(alpha, beta, 0.025), betaincinv(alpha, beta, 0.975)
    data = []
    for row, photo in enumerate(PHOTO_TYPES):
        arms = [grid[(row, col)] for col in range(4)]
        offset = -0.12 if row == 0 else 0.12
        data.append(
            {
                "type": "scatter",
                "x": [col + offset for col in range(4)],
                "y": _floats(mean[arms]),
                "error_y": {
                    "type": "data",
                    "array": _floats(hi[arms] - mean[arms]),
                    "arrayminus": _floats(mean[arms] - lo[arms]),
                    "color": PHOTO_COLORS[photo],
                    "thickness": 2,
                    "width": 0,
                },
                "mode": "markers",
                "marker": {"size": 10, "color": PHOTO_COLORS[photo], "line": {"color": SURFACE, "width": 2}},
                "name": PHOTO_NAMES[photo],
                "customdata": [[float(lo[a]), float(hi[a])] for a in arms],
                "hovertemplate": "%{y:.2%} (95%: %{customdata[0]:.2%} to %{customdata[1]:.2%})"
                f"<extra>{PHOTO_NAMES[photo]}</extra>",
            }
        )
    probs = p_worn_better(alpha, beta, photo_types, styles, np.random.default_rng(0))
    top = float(np.nanmax(hi)) if len(hi) else 0.1
    annotations = [
        {
            "x": col, "y": top * 1.08, "text": f"P(worn better) {probs[style]:.2f}", "showarrow": False,
            "font": {"size": 11, "color": MUTED},
        }
        for col, style in enumerate(STYLES)
    ]
    layout = _layout(
        "Worn on feet vs. shoe only, within each banner style",
        showlegend=True,
        annotations=annotations,
        xaxis=_axis(tickvals=[0, 1, 2, 3], ticktext=[STYLE_NAMES[s] for s in STYLES], range=[-0.5, 3.5]),
        yaxis=_axis(tickformat=".0%", rangemode="tozero", range=[0, top * 1.18]),
    )
    return {"data": data, "layout": layout}


# --- position bias ---------------------------------------------------------------------------


def position(impressions, clicks, expected_ratio: float | None = None) -> dict:
    """Click-through rate in the left and right slots, with 95% intervals."""
    n = np.asarray(impressions, float)
    c = np.asarray(clicks, float)
    a, b = 1 + c, 1 + n - c
    mean = np.where(n > 0, c / np.maximum(n, 1), 0.0)
    lo, hi = betaincinv(a, b, 0.025), betaincinv(a, b, 0.975)
    data = [
        {
            "type": "bar",
            "x": ["Left slot", "Right slot"],
            "y": _floats(mean),
            "marker": {"color": SERIES[0]},
            "error_y": {
                "type": "data",
                "array": _floats(np.maximum(hi - mean, 0)),
                "arrayminus": _floats(np.maximum(mean - lo, 0)),
                "color": MUTED,
                "thickness": 1.5,
                "width": 6,
            },
            "customdata": [[int(n[i]), int(c[i])] for i in range(2)],
            "hovertemplate": "%{y:.2%} from %{customdata[1]} clicks on %{customdata[0]} impressions<extra></extra>",
            "width": 0.5,
        }
    ]
    ratio = mean[0] / mean[1] if mean[1] > 0 else float("nan")
    note = f"Measured left/right ratio: {ratio:.2f}" if np.isfinite(ratio) else "Not enough clicks yet"
    if expected_ratio is not None:
        note += f" · the bots' built-in bias implies {expected_ratio:.2f}"
    layout = _layout(
        "Left vs. right slot",
        annotations=[
            {"text": note, "xref": "paper", "yref": "paper", "x": 0, "y": 1.02, "xanchor": "left",
             "yanchor": "bottom", "showarrow": False, "font": {"size": 11, "color": MUTED}}
        ],
        xaxis=_axis(),
        yaxis=_axis(tickformat=".1%", rangemode="tozero"),
        bargap=0.4,
    )
    layout["margin"]["t"] = 64
    return {"data": data, "layout": layout}


# --- click timing ----------------------------------------------------------------------------


def click_delay(delays, late: int, window: float = 15.0, bin_seconds: float = 0.5) -> dict:
    """Histogram of seconds from showing an ad to its click, with the 15 s window marked."""
    delays = np.asarray(delays, float)
    edges = np.arange(0, window + bin_seconds, bin_seconds)
    counts, _ = np.histogram(np.clip(delays, 0, window - 1e-9), bins=edges)
    centers = (edges[:-1] + edges[1:]) / 2
    median = float(np.median(delays)) if len(delays) else float("nan")
    data = [
        {
            "type": "bar",
            "x": _floats(centers),
            "y": [int(v) for v in counts],
            "marker": {"color": SERIES[0]},
            "width": bin_seconds * 0.9,
            "hovertemplate": "%{x:.1f} s: %{y} clicks<extra></extra>",
        }
    ]
    note = f"{len(delays):,} counted clicks"
    if np.isfinite(median):
        note += f" · median {median:.1f} s"
    note += f" · {late:,} late (after the window, not counted)"
    layout = _layout(
        "Seconds from showing an ad to its click",
        shapes=[
            {"type": "line", "x0": window, "x1": window, "yref": "paper", "y0": 0, "y1": 1,
             "line": {"color": MUTED, "width": 1.5, "dash": "dash"}}
        ],
        annotations=[
            {"text": note, "xref": "paper", "yref": "paper", "x": 0, "y": 1.02, "xanchor": "left",
             "yanchor": "bottom", "showarrow": False, "font": {"size": 11, "color": MUTED}},
            {"text": "15 s window ends", "x": window, "yref": "paper", "y": 0.98, "xanchor": "right",
             "showarrow": False, "font": {"size": 11, "color": MUTED}},
        ],
        xaxis=_axis(range=[0, window + 0.5], ticksuffix=" s"),
        yaxis=_axis(rangemode="tozero"),
        bargap=0.05,
    )
    layout["margin"]["t"] = 64
    return {"data": data, "layout": layout}


def uniform_regret_increment(pageviews: float, ctrs, k: int = 2) -> float:
    """Expected clicks lost by a uniform split over `pageviews` pairs, for the given true CTRs."""
    ctrs = np.asarray(ctrs, float)
    best = np.sort(ctrs)[-k:].sum()
    return float(pageviews * (best - k * ctrs.mean()))


__all__ = [
    "SERIES",
    "click_delay",
    "p_worn_better",
    "position",
    "posteriors",
    "regret",
    "traffic",
    "uniform_regret_increment",
    "worn_vs_shoe",
]
