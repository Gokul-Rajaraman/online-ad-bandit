"""The stats page's data: snapshots, regret, the conclusive moment, and the figures."""

import json

import numpy as np
import plotly.graph_objects as go
import pytest

from adbandit import load_scenario
from ads import experiments, store
from ads.models import Experiment, Impression, Snapshot

pytestmark = pytest.mark.django_db


def serve_and_click(client, user, n, bot_key=None, click_left=True):
    extra = {"HTTP_X_BOT_KEY": bot_key} if bot_key else {}
    for _ in range(n):
        resp = client.post("/api/slots", data=json.dumps({"u": user}), content_type="application/json", **extra)
        ads = resp.json()["ads"]
        if click_left:
            client.get(ads[0]["href"])


def test_snapshot_scores_bot_traffic_against_the_hidden_truth(client, r, catalog, user, clock, worker, settings):
    exp = experiments.create("bots", "bots", "default")
    serve_and_click(client, user, 30, bot_key=settings.BOT_KEY)
    worker.drain(now=clock.advance(20))
    snap = worker.snapshot()

    sc = load_scenario("default")
    pop, best = np.asarray(sc.ctrs), sc.best_pair_value(0)
    arms = np.array(Impression.objects.filter(experiment=exp).values_list("arm_id", flat=True))
    assert len(arms) == 60
    assert snap.regret == pytest.approx(float((best / 2 - pop[arms]).sum()))
    assert snap.uniform_regret == pytest.approx(30 * (best - 2 * pop.mean()))
    assert sum(snap.served_bot) == 60

    assert worker.snapshot() is None  # nothing new served: no extra row


def test_human_traffic_has_no_regret(client, r, catalog, user, clock, worker):
    experiments.create("people", "live")
    serve_and_click(client, user, 10)
    worker.drain(now=clock.advance(20))
    snap = worker.snapshot()
    assert snap.regret == 0 and sum(snap.served) == 20 and sum(snap.served_bot) == 0


def test_conclusive_moment_is_recorded_once(exp, r, worker):
    counts = {f"{a}:{k}": v for a in range(8) for k, v in (("s", 20), ("f", 1980), ("n", 2000))}
    counts.update({"0:s": 200, "0:f": 1800})
    r.hset(store.arms_key(exp.id), mapping=counts)
    worker.snapshot()
    exp.refresh_from_db()
    assert exp.concluded_at is not None and exp.config["leader"] == 0
    first = exp.concluded_at

    r.hincrby(store.arms_key(exp.id), "1:n", 1)  # more traffic, still conclusive
    worker.snapshot()
    exp.refresh_from_db()
    assert exp.concluded_at == first


def test_full_stats_have_valid_figures(client, r, catalog, user, clock, worker, settings):
    exp = experiments.create("bots", "bots", "default")
    for _ in range(3):
        serve_and_click(client, user, 10, bot_key=settings.BOT_KEY)
        worker.drain(now=clock.advance(20))
        worker.snapshot()
    data = client.get("/api/stats?figures=1").json()

    assert set(data["figures"]) == {"posteriors", "worn_vs_shoe", "position", "click_delay", "traffic", "regret"}
    for name, fig in data["figures"].items():
        go.Figure(fig)  # raises if Plotly can't draw it
    assert data["experiment_info"]["kind"] == "bots"
    assert data["visitors"]["bots"]["impressions"] == 60 and data["visitors"]["humans"]["impressions"] == 0
    assert data["health"]["slots_ms_p50"] is not None
    assert set(data["worn_better"]) == {"classic_fade", "classic_static", "neon_fade", "neon_flash"}
    assert Snapshot.objects.filter(experiment=exp).count() == 3


def test_live_experiment_has_no_regret_chart(client, r, catalog, user, clock, worker):
    experiments.create("people", "live")
    for _ in range(2):
        serve_and_click(client, user, 5)
        worker.drain(now=clock.advance(20))
        worker.snapshot()
    figs = client.get("/api/stats?figures=1").json()["figures"]
    assert "regret" not in figs and "traffic" in figs


def test_archived_experiment_stats_still_load(client, r, catalog, user, clock, worker):
    old = experiments.create("old", "live")
    serve_and_click(client, user, 5)
    worker.drain(now=clock.advance(20))
    experiments.create("new", "live")
    data = client.get(f"/api/stats?experiment={old.id}&figures=1").json()
    assert data["experiment_info"]["status"] == Experiment.Status.ARCHIVED
    assert data["clicks"] == 5


def test_guardrail_pause_and_conclusive_moment_reach_the_stats_page(client, exp, r, worker):
    counts = {f"{a}:{k}": v for a in range(8) for k, v in (("s", 20), ("f", 1980), ("n", 2000))}
    counts.update({"0:s": 200, "0:f": 1800, "7:d": 200})
    r.hset(store.arms_key(exp.id), mapping=counts)
    assert worker.run_guardrail() == [7]
    worker.snapshot()
    data = client.get("/api/stats?figures=1").json()

    assert data["arms"][7]["status"] == "paused"
    assert [(p["arm"], p["impressions"], p["dismissals"]) for p in data["pauses"]] == [(7, 2000, 200)]
    assert data["experiment_info"]["concluded_at"] is not None
    assert data["experiment_info"]["conclusive_leader"] == 0


def test_reference_run_has_the_api_shape():
    from pathlib import Path

    ref = json.loads((Path(__file__).resolve().parents[2] / "web" / "data" / "reference.json").read_text("utf-8"))
    for key in ("arms", "leader", "experiment_info", "visitors", "pauses", "figures", "value_remaining_95"):
        assert key in ref
    assert len(ref["arms"]) == 8
    for fig in ref["figures"].values():
        go.Figure(fig)
