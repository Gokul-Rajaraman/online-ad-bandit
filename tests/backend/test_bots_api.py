"""Bots on demand: the admin controls, and bots visiting a real test server over HTTP."""

import asyncio
import json
import time

import pytest

from adbandit import load_scenario
from ads import experiments, store
from ads.models import Click, Impression, Visitor
from bots_runner.runner import BotRunner


def post(client, url, body, **extra):
    return client.post(url, data=json.dumps(body), content_type="application/json", **extra)


@pytest.mark.django_db
def test_starting_bots_needs_the_admin_key(client, exp, admin):
    assert post(client, "/api/bots", {"minutes": 1}).status_code == 403
    assert client.delete("/api/bots").status_code == 403
    assert client.get("/api/bots").json() == {"running": False}


@pytest.mark.django_db
def test_bots_start_and_stop(client, exp, admin, r):
    resp = post(client, "/api/bots", {"minutes": 5, "rate": "fast"}, **admin)
    assert resp.status_code == 200
    status = client.get("/api/bots").json()
    assert status["running"] and status["experiment"] == exp.id and status["rate"] == "fast"
    assert 295 <= status["seconds_left"] <= 300
    assert client.delete("/api/bots", **admin).json() == {"running": False}


@pytest.mark.django_db
def test_bots_are_refused_on_a_live_experiment(client, r, catalog, admin):
    experiments.create("demo for a friend", "live")
    resp = post(client, "/api/bots", {"minutes": 5}, **admin)
    assert resp.status_code == 409 and "live" in resp.json()["error"]


@pytest.mark.django_db
def test_switching_experiments_stops_the_bots(client, exp, admin, r):
    post(client, "/api/bots", {"minutes": 5}, **admin)
    experiments.create("next", "bots")
    assert not r.exists(store.BOTS_RUN)


@pytest.mark.django_db
def test_bad_bot_requests(client, exp, admin):
    assert post(client, "/api/bots", {"minutes": 60}, **admin).status_code == 409
    assert post(client, "/api/bots", {"minutes": "soon"}, **admin).status_code == 400
    assert post(client, "/api/bots", {"rate": "ludicrous"}, **admin).status_code == 409


@pytest.mark.django_db
def test_unknown_or_path_scenarios_are_rejected(r, catalog):
    for bad in ("nope", "../../etc/passwd", "C:/x.json"):
        with pytest.raises(experiments.ExperimentError):
            experiments.create("x", "bots", bad)


@pytest.mark.django_db(transaction=True)
def test_bots_visit_through_the_public_api(live_server, r, catalog, worker, settings):
    exp = experiments.create("bots", "bots", "demo")
    runner = BotRunner(
        live_server.url, settings.BOT_KEY, load_scenario("demo"), arrival_rate=0.4, seed=1,
        time_scale=0.01, max_bots=15,  # 100x faster: a 15 s rotation takes 0.15 s
    )
    stats = asyncio.run(runner.run(time.monotonic() + 2.0))
    worker.drain(now=time.time() + 30)  # every window has closed

    assert stats.errors == 0 and stats.pageviews > 10
    imps = Impression.objects.filter(experiment=exp)
    assert imps.count() == 2 * stats.pageviews
    assert not Visitor.objects.filter(is_bot=False).exists()  # the bot key marks them as bots
    assert not imps.filter(reward__isnull=True).exists()
    counted = Click.objects.filter(impression__experiment=exp, late=False).count()
    assert counted == stats.outcomes.get("counted", 0) == stats.clicks
    assert imps.filter(reward=1).count() == counted


@pytest.mark.django_db
def test_admin_check_tells_a_right_key_from_a_wrong_one(client, admin):
    assert client.post("/api/admin/check", **admin).json() == {"ok": True}
    assert client.post("/api/admin/check", HTTP_X_ADMIN_KEY="guess").status_code == 403
    assert client.post("/api/admin/check").status_code == 403
