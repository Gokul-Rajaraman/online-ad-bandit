"""The live API against real Postgres and Redis: serving, click windows, experiments, concurrency."""

import json
import threading
import uuid

import pytest
from django.test import Client

from ads import experiments, serving, store
from ads.models import ArmPause, Click, Experiment, Impression

pytestmark = pytest.mark.django_db


# --- helpers ---------------------------------------------------------------------------------


def post(client, url, body, **extra):
    return client.post(url, data=json.dumps(body), content_type="application/json", **extra)


def get_slots(client, user, **body):
    resp = post(client, "/api/slots", {"u": user, **body})
    assert resp.status_code == 200, resp.content
    return resp.json()


def count(r, exp_id, arm, kind):
    return int(r.hget(store.arms_key(exp_id), f"{arm}:{kind}") or 0)


def total(r, exp_id, kind):
    return sum(int(v) for k, v in r.hgetall(store.arms_key(exp_id)).items() if k.endswith(f":{kind}"))


def outcome_of(resp):
    assert resp.status_code == 302
    return resp["Location"].split("outcome=")[1].split("&")[0]


def reward(imp_id):
    return Impression.objects.get(id=imp_id).reward


# --- serving ---------------------------------------------------------------------------------


def test_pair_has_two_different_arms_one_per_side(client, exp, user, clock):
    data = get_slots(client, user)
    ads = data["ads"]
    assert [a["side"] for a in ads] == ["left", "right"]
    assert ads[0]["arm"] != ads[1]["arm"]
    assert all(a["src"].endswith(".svg") and "/c/" in a["href"] for a in ads)
    assert data["experiment"] == exp.id


def test_single_slot_request_avoids_the_arm_still_showing(client, exp, user, clock):
    for _ in range(30):
        ads = get_slots(client, user, sides=["right"], showing=0)["ads"]
        assert len(ads) == 1 and ads[0]["side"] == "right" and ads[0]["arm"] != 0


def test_an_ad_still_in_its_learning_phase_gets_a_slot(client, exp, user, clock, r):
    # Arm 0 is far ahead and every arm has 500 showings, except arm 5, which has 4 and no clicks.
    counts = {}
    for arm in range(8):
        n, s = (4, 0) if arm == 5 else (500, 60 if arm == 0 else 15)
        counts.update({f"{arm}:n": n, f"{arm}:s": s, f"{arm}:f": n - s})
    r.hset(store.arms_key(exp.id), mapping=counts)
    for _ in range(20):
        assert 5 in {ad["arm"] for ad in get_slots(client, str(uuid.uuid4()))["ads"]}

    r.hset(store.arms_key(exp.id), mapping={"5:n": 10, "5:f": 10})  # learning phase over
    shown = sum(5 in {ad["arm"] for ad in get_slots(client, str(uuid.uuid4()))["ads"]} for _ in range(40))
    assert shown < 10


def test_new_ads_never_repeat_a_photo_on_screen(client, exp, user, clock):
    ads = get_slots(client, user)["ads"]
    assert ads[0]["photo"] != ads[1]["photo"]
    for _ in range(60):
        left, right = ads
        new = get_slots(client, user, sides=["left"], showing=right["arm"],
                        avoid_photos=[right["photo"], left["photo"]])["ads"][0]
        assert new["photo"] not in {left["photo"], right["photo"]}
        ads = [new, right]


def test_photo_rule_keeps_every_photo_equally_likely():
    """Skipping on-screen photos doesn't favour any photo of an arm, so the arms stay comparable."""
    import numpy as np

    creatives = [(i, f"c{i}.svg", f"p{i}.jpg") for i in range(5)]
    g = np.random.default_rng(0)
    counts = dict.fromkeys(range(5), 0)
    previous = {"left": creatives[0], "right": creatives[1]}
    for _ in range(20000):
        side = "left" if g.random() < 0.5 else "right"
        other = previous["right" if side == "left" else "left"]
        pick = serving.pick_creative(creatives, {previous[side][2], other[2]}, g)
        counts[pick[0]] += 1
        previous[side] = pick
    shares = np.array(list(counts.values())) / 20000
    assert np.all(np.abs(shares - 0.2) < 0.01)


def test_avoid_photos_must_be_a_short_list(client, exp, user):
    resp = post(client, "/api/slots", {"u": user, "avoid_photos": "x.jpg"})
    assert resp.status_code == 400


def test_bad_requests_are_rejected(client, exp, user):
    assert post(client, "/api/slots", {}).status_code == 400
    assert post(client, "/api/slots", {"u": "not-a-uuid"}).status_code == 400
    assert post(client, "/api/slots", {"u": user, "sides": ["middle"]}).status_code == 400
    assert post(client, "/api/slots", {"u": user, "sides": ["left", "left"]}).status_code == 400


def test_no_active_experiment_returns_503(client, r, catalog, user):
    assert post(client, "/api/slots", {"u": user}).status_code == 503


# --- clicks and click windows ------------------------------------------------------------------


def test_click_counts_at_once_and_opens_the_demo_page(client, exp, user, clock, worker, r, settings):
    left, right = get_slots(client, user)["ads"]
    clock.advance(3)
    resp = client.get(left["href"])
    assert resp["Location"].startswith(settings.DEMO_AD_URL)
    assert outcome_of(resp) == "counted"

    worker.drain(now=clock.t)  # 3 s in: both windows still open
    assert count(r, exp.id, left["arm"], "s") == 1  # in the posterior before the window closes
    assert reward(left["impression_id"]) is None

    clock.advance(20)
    worker.drain(now=clock.t)
    assert count(r, exp.id, left["arm"], "f") == 0
    assert count(r, exp.id, right["arm"], "f") == 1
    assert reward(left["impression_id"]) == 1 and reward(right["impression_id"]) == 0
    c = Click.objects.get(impression_id=left["impression_id"])
    assert c.delay_ms == 3000 and not c.late


def test_click_after_the_window_is_late_and_does_not_count(client, exp, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    clock.advance(16)  # past the deadline, before the worker has closed the window
    assert outcome_of(client.get(ad["href"])) == "late"
    worker.drain(now=clock.t)
    assert count(r, exp.id, ad["arm"], "s") == 0
    assert count(r, exp.id, ad["arm"], "f") == 1
    assert Click.objects.get(impression_id=ad["impression_id"]).late


def test_second_click_on_the_same_ad_counts_once(client, exp, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    assert outcome_of(client.get(ad["href"])) == "counted"
    assert outcome_of(client.get(ad["href"])) == "duplicate"
    worker.drain(now=clock.advance(20))
    assert total(r, exp.id, "s") == 1


def test_click_from_another_visitor_is_ignored(client, exp, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    stranger = ad["href"].replace(user, str(uuid.uuid4()))
    assert outcome_of(client.get(stranger)) == "unknown"
    worker.drain(now=clock.t)
    assert total(r, exp.id, "s") == 0


def test_pause_keeps_the_remaining_time(client, exp, user, clock, worker, r):
    ads = get_slots(client, user)["ads"]
    ids = [a["impression_id"] for a in ads]
    clock.advance(5)  # 10 s left on both
    assert post(client, "/api/pause", {"u": user, "impression_ids": ids}).json() == {"changed": 2}

    worker.drain(now=clock.advance(100))  # away for 100 s: nothing closes
    assert [reward(i) for i in ids] == [None, None]

    assert post(client, "/api/resume", {"u": user, "impression_ids": ids}).json() == {"changed": 2}
    worker.drain(now=clock.advance(9.5))
    assert [reward(i) for i in ids] == [None, None]
    worker.drain(now=clock.advance(1))
    assert [reward(i) for i in ids] == [0, 0]
    assert total(r, exp.id, "f") == 2


def test_window_paused_too_long_closes_as_a_no_click(client, exp, user, clock, worker, settings):
    ids = [a["impression_id"] for a in get_slots(client, user)["ads"]]
    post(client, "/api/pause", {"u": user, "impression_ids": ids})
    worker.drain(now=clock.advance(settings.PAUSE_LIMIT_SECONDS + 1))
    assert [reward(i) for i in ids] == [0, 0]
    assert post(client, "/api/resume", {"u": user, "impression_ids": ids}).json() == {"changed": 0}


def test_clicked_window_is_not_paused(client, exp, user, clock):
    left, right = get_slots(client, user)["ads"]
    client.get(left["href"])
    ids = [left["impression_id"], right["impression_id"]]
    assert post(client, "/api/pause", {"u": user, "impression_ids": ids}).json() == {"changed": 1}


def test_leaving_the_page_closes_its_windows_now(client, exp, user, clock, worker):
    ids = [a["impression_id"] for a in get_slots(client, user)["ads"]]
    clock.advance(2)
    assert post(client, "/api/leave", {"u": user, "impression_ids": ids}).json() == {"changed": 2}
    worker.drain(now=clock.t)
    assert [reward(i) for i in ids] == [0, 0]


# --- not interested ---------------------------------------------------------------------------


def test_dismissed_arm_is_avoided_for_that_visitor(client, exp, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    resp = post(client, "/api/dismiss", {"u": user, "impression_id": ad["impression_id"]})
    assert resp.json() == {"outcome": "counted"}
    worker.drain(now=clock.t)  # the dismissed ad's window closes at once
    assert reward(ad["impression_id"]) == 0
    assert count(r, exp.id, ad["arm"], "d") == 1
    for _ in range(20):
        assert ad["arm"] not in [a["arm"] for a in get_slots(client, user)["ads"]]


def test_visitor_who_dismissed_every_arm_still_gets_two_ads(client, exp, user, clock):
    dismissed = set()
    for _ in range(100):
        for ad in get_slots(client, user)["ads"]:
            post(client, "/api/dismiss", {"u": user, "impression_id": ad["impression_id"]})
            dismissed.add(ad["arm"])
        if len(dismissed) == 8:
            break
    assert len(dismissed) == 8
    ads = get_slots(client, user)["ads"]
    assert len(ads) == 2 and ads[0]["arm"] != ads[1]["arm"]


def test_guardrail_pauses_an_annoying_arm(client, exp, user, r, worker):
    r.hset(store.arms_key(exp.id), mapping={"7:f": 400, "7:d": 40})
    assert worker.run_guardrail() == [7]
    assert ArmPause.objects.filter(experiment=exp, arm_id=7).exists()
    for _ in range(30):
        assert 7 not in [a["arm"] for a in get_slots(client, user)["ads"]]


def test_guardrail_always_leaves_two_arms(exp, r, worker):
    r.hset(store.arms_key(exp.id), mapping={f"{a}:{k}": v for a in range(8) for k, v in (("f", 400), ("d", 40))})
    worker.run_guardrail()
    assert len(r.hgetall(store.status_key(exp.id))) == 6


# --- several visitors at once -------------------------------------------------------------------


def test_simultaneous_clicks_from_many_visitors_all_count(exp, clock, worker, r):
    n = 40
    start = threading.Barrier(n)
    outcomes, errors = [], []

    def visitor():
        try:
            c = Client()
            u = str(uuid.uuid4())
            start.wait()
            ad = get_slots(c, u)["ads"][0]
            outcomes.append(outcome_of(c.get(ad["href"])))
        except Exception as e:  # surfaced below; a thread can't fail the test directly
            errors.append(e)

    threads = [threading.Thread(target=visitor) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert outcomes == ["counted"] * n
    worker.drain(now=clock.advance(20))
    assert total(r, exp.id, "s") == n
    assert total(r, exp.id, "f") == n  # the other ad of each pair
    assert Click.objects.count() == n


def test_each_process_gets_its_own_random_seed(monkeypatch):
    first = serving.rng()
    assert serving.rng() is first  # same process: same generator
    real_pid = serving.os.getpid()
    monkeypatch.setattr(serving.os, "getpid", lambda: real_pid + 1)  # as if gunicorn forked
    second = serving.rng()
    assert second is not first
    assert second.bit_generator.state != first.bit_generator.state


# --- experiments ----------------------------------------------------------------------------


def test_experiment_controls_need_the_admin_key(client, exp, admin):
    assert post(client, "/api/experiments", {"name": "x"}).status_code == 403
    assert post(client, "/api/experiments", {"name": "x"}, HTTP_X_ADMIN_KEY="wrong").status_code == 403
    assert client.post(f"/api/experiments/{exp.id}/activate").status_code == 403
    assert client.delete(f"/api/experiments/{exp.id}").status_code == 403
    assert client.get("/api/experiments").status_code == 200  # anyone can look


def test_new_experiment_starts_at_the_prior_and_archives_the_old_one(client, exp, admin, user, clock, worker, r):
    client.get(get_slots(client, user)["ads"][0]["href"])
    worker.drain(now=clock.advance(20))

    resp = post(client, "/api/experiments", {"name": "demo", "kind": "live"}, **admin)
    assert resp.status_code == 201
    new = resp.json()
    assert new["kind"] == "live" and new["status"] == "active"
    assert get_slots(client, user)["experiment"] == new["id"]

    stats = client.get("/api/stats").json()
    assert stats["experiment"] == new["id"]
    assert stats["clicks"] == 0 and {a["posterior_mean"] for a in stats["arms"]} == {0.05}
    assert client.get(f"/api/stats?experiment={exp.id}").json()["clicks"] == 1
    statuses = {e["id"]: e["status"] for e in client.get("/api/experiments").json()["experiments"]}
    assert statuses == {exp.id: "archived", new["id"]: "active"}


def test_ad_in_flight_stays_with_its_experiment(client, exp, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    new = experiments.create("next", "live")
    client.get(ad["href"])  # clicked after the switch
    worker.drain(now=clock.advance(20))
    assert count(r, exp.id, ad["arm"], "s") == 1
    assert total(r, new.id, "s") == 0 and total(r, new.id, "f") == 0


def test_the_active_experiment_cannot_be_deleted(client, exp, admin):
    assert client.delete(f"/api/experiments/{exp.id}", **admin).status_code == 409
    assert Experiment.objects.filter(pk=exp.id).exists()


def test_deleting_an_archived_experiment_removes_its_data(client, exp, admin, user, clock, worker, r):
    ad = get_slots(client, user)["ads"][0]
    post(client, "/api/dismiss", {"u": user, "impression_id": ad["impression_id"]})
    worker.drain(now=clock.advance(20))
    experiments.create("next", "bots")

    assert client.delete(f"/api/experiments/{exp.id}", **admin).status_code == 200
    assert not Experiment.objects.filter(pk=exp.id).exists()
    assert not Impression.objects.filter(experiment_id=exp.id).exists()
    assert not r.exists(store.arms_key(exp.id))
    assert not r.exists(store.dismissed_key(exp.id, user))


def test_make_active_rebuilds_a_posterior_redis_lost(client, exp, admin, user, clock, worker, r):
    for _ in range(5):
        left, right = get_slots(client, user)["ads"]
        client.get(left["href"])
        post(client, "/api/dismiss", {"u": user, "impression_id": right["impression_id"]})
        worker.drain(now=clock.advance(20))
    before = r.hgetall(store.arms_key(exp.id))
    dismissed = r.smembers(store.dismissed_key(exp.id, user))

    experiments.create("next", "live")
    r.delete(store.arms_key(exp.id), store.dismissed_key(exp.id, user))  # as if Redis lost them

    assert client.post(f"/api/experiments/{exp.id}/activate", **admin).status_code == 200
    assert r.hgetall(store.arms_key(exp.id)) == before
    assert r.smembers(store.dismissed_key(exp.id, user)) == dismissed
    assert get_slots(client, user)["experiment"] == exp.id


def test_stats_summary_at_the_prior(client, exp):
    stats = client.get("/api/stats").json()
    assert len(stats["arms"]) == 8
    assert stats["impressions"] == 0 and not stats["conclusive"]
    assert abs(sum(a["p_best"] for a in stats["arms"]) - 1) < 1e-9


def test_stats_show_a_click_as_soon_as_the_worker_applies_it(client, exp, user, clock, worker):
    ad = get_slots(client, user)["ads"][0]
    client.get(ad["href"])
    assert client.get("/api/stats").json()["clicks"] == 0  # cached before the worker ran
    worker.drain(now=clock.t)
    assert client.get("/api/stats").json()["clicks"] == 1  # the worker dropped the stale cache
