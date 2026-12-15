"""HTTP endpoints. Each view checks its input and calls `serving`, `experiments` or `stats`.

No cookies are used: the page sends a random visitor id it keeps in localStorage. So the API views
are exempt from CSRF, and the admin actions are protected by the X-Admin-Key header instead.
"""

from __future__ import annotations

import hmac
import json
import time
import uuid
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from ads import experiments, serving, stats
from ads.catalog import catalog
from ads.models import Experiment


class BadRequest(Exception):
    pass


def _json_body(request) -> dict:
    # sendBeacon posts text/plain, so parse the body whatever its content type says.
    try:
        data = json.loads(request.body or b"{}")
    except ValueError as e:
        raise BadRequest("body must be JSON") from e
    if not isinstance(data, dict):
        raise BadRequest("body must be a JSON object")
    return data


def _uuid(value, name: str) -> str:
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError) as e:
        raise BadRequest(f"{name} must be a UUID") from e


def _uuid_list(value, name: str, limit: int = 10) -> list[str]:
    if not isinstance(value, list) or len(value) > limit:
        raise BadRequest(f"{name} must be a list of at most {limit} ids")
    return [_uuid(v, name) for v in value]


def api(view):
    """JSON errors, no caching, no CSRF."""

    @csrf_exempt
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            response = view(request, *args, **kwargs)
        except BadRequest as e:
            response = JsonResponse({"error": str(e)}, status=400)
        except serving.NoActiveExperiment:
            response = JsonResponse({"error": "no active experiment"}, status=503)
        except experiments.ExperimentError as e:
            response = JsonResponse({"error": str(e)}, status=409)
        response["Cache-Control"] = "no-store"
        return response

    return wrapper


def admin_only(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        key = request.headers.get("X-Admin-Key", "")
        if not hmac.compare_digest(key.encode(), settings.ADMIN_KEY.encode()):
            return JsonResponse({"error": "admin key required"}, status=403)
        return view(request, *args, **kwargs)

    return wrapper


@api
@require_POST
@admin_only
def admin_check(request):
    """Lets the stats page confirm a key before it shows the admin controls."""
    return JsonResponse({"ok": True})


def _is_bot(request) -> bool:
    key = request.headers.get("X-Bot-Key", "")
    return bool(key) and hmac.compare_digest(key.encode(), settings.BOT_KEY.encode())


# --- visitor endpoints ---------------------------------------------------------------------


@api
@require_GET
def health(request):
    return JsonResponse({"ok": True, "experiment": experiments.active_id()})


@api
@require_POST
def slots(request):
    """Body: {u, s?, sides?: ["left","right"], showing?: arm, avoid_photos?: [photo]}.

    Returns one ad per requested side.
    """
    body = _json_body(request)
    user = _uuid(body.get("u"), "u")
    session = _uuid(body["s"], "s") if body.get("s") else None
    sides = body.get("sides", list(serving.SIDES))
    if not isinstance(sides, list) or not sides or len(set(sides)) != len(sides) or not set(sides) <= set(serving.SIDES):
        raise BadRequest("sides must be a non-empty list of 'left' and/or 'right'")
    showing = body.get("showing")
    if showing is not None and (not isinstance(showing, int) or isinstance(showing, bool)):
        raise BadRequest("showing must be an arm id")
    avoid_photos = body.get("avoid_photos", [])
    if not isinstance(avoid_photos, list) or len(avoid_photos) > 4 or not all(isinstance(p, str) for p in avoid_photos):
        raise BadRequest("avoid_photos must be a short list of photo names")

    started = time.perf_counter()
    exp, ads = serving.serve(
        user, sides, showing, session=session, is_bot=_is_bot(request), avoid_photos=avoid_photos
    )
    serving.record_latency((time.perf_counter() - started) * 1000)
    return JsonResponse(
        {
            "experiment": exp,
            "window_seconds": settings.CLICK_WINDOW_SECONDS,
            "ads": [
                {
                    "side": ad.side,
                    "impression_id": ad.impression_id,
                    "arm": ad.arm,
                    "label": ad.label,
                    "src": ad.src,
                    "photo": ad.photo,
                    "href": request.build_absolute_uri(f"/c/{ad.impression_id}?" + urlencode({"u": user})),
                }
                for ad in ads
            ],
        }
    )


@csrf_exempt
@require_GET
def click(request, imp_id):
    """An ad link. Records the click, then sends the visitor to the demo-ad page in the new tab."""
    user = request.GET.get("u", "")
    try:
        user = str(uuid.UUID(user))
        outcome, arm = serving.click(user, str(imp_id))
    except ValueError:
        outcome, arm = "unknown", None
    params = {"outcome": outcome}
    if arm is not None:
        params["ad"] = catalog()[arm].label
    response = HttpResponseRedirect(f"{settings.DEMO_AD_URL}?{urlencode(params)}")
    response["Cache-Control"] = "no-store"
    return response


@api
@require_POST
def dismiss(request):
    body = _json_body(request)
    outcome = serving.dismiss(_uuid(body.get("u"), "u"), _uuid(body.get("impression_id"), "impression_id"))
    return JsonResponse({"outcome": outcome})


def _window_action(action):
    @api
    @require_POST
    def view(request):
        body = _json_body(request)
        n = action(_uuid(body.get("u"), "u"), _uuid_list(body.get("impression_ids", []), "impression_ids"))
        return JsonResponse({"changed": n})

    return view


pause = _window_action(serving.pause)
resume = _window_action(serving.resume)
leave = _window_action(serving.leave)


# --- stats and experiments -----------------------------------------------------------------


@api
@require_GET
def stats_view(request):
    exp = request.GET.get("experiment") or experiments.active_id()
    if exp is None:
        raise serving.NoActiveExperiment
    try:
        exp = int(exp)
    except ValueError as e:
        raise BadRequest("experiment must be an id") from e
    if not Experiment.objects.filter(pk=exp).exists():
        return JsonResponse({"error": "no such experiment"}, status=404)
    if request.GET.get("figures") == "1":
        return JsonResponse(stats.full(exp))
    return JsonResponse(stats.summary(exp))


def _experiment_json(e: Experiment) -> dict:
    return {
        "id": e.id,
        "name": e.name,
        "kind": e.kind,
        "scenario": e.scenario,
        "status": e.status,
        "bot_rate": e.bot_rate,
        "created_at": e.created_at.isoformat(),
        "activated_at": e.activated_at.isoformat() if e.activated_at else None,
        "archived_at": e.archived_at.isoformat() if e.archived_at else None,
    }


@api
@require_http_methods(["GET", "POST"])
def experiment_list(request):
    if request.method == "GET":
        return JsonResponse({"experiments": [_experiment_json(e) for e in Experiment.objects.all()]})
    return _create_experiment(request)


@admin_only
def _create_experiment(request):
    body = _json_body(request)
    exp = experiments.create(
        str(body.get("name", ""))[:100], body.get("kind", "bots"), str(body.get("scenario", "default"))[:50]
    )
    return JsonResponse(_experiment_json(exp), status=201)


@api
@require_POST
@admin_only
def experiment_activate(request, exp_id: int):
    return JsonResponse(_experiment_json(experiments.activate(exp_id)))


@api
@require_http_methods(["GET", "POST", "DELETE"])
def bots(request):
    """GET: are bots running? POST {minutes, rate}: start them (admin). DELETE: stop them (admin)."""
    if request.method == "GET":
        return JsonResponse(experiments.bots_status())
    return _change_bots(request)


@admin_only
def _change_bots(request):
    if request.method == "DELETE":
        return JsonResponse(experiments.stop_bots())
    body = _json_body(request)
    try:
        minutes = float(body.get("minutes", 5))
    except (TypeError, ValueError) as e:
        raise BadRequest("minutes must be a number") from e
    return JsonResponse(experiments.start_bots(minutes, str(body.get("rate", "slow"))))


@api
@require_http_methods(["DELETE"])
@admin_only
def experiment_delete(request, exp_id: int):
    experiments.delete(exp_id)
    return JsonResponse({"deleted": exp_id})
