"""The single call to the free routing API (OSRM)."""

from dataclasses import dataclass

import requests
from django.conf import settings
from django.core.cache import cache

from .errors import NoRouteFound, UpstreamBusy, UpstreamError, UpstreamTimeout
from .geo import decode_polyline, sample_route, simplify

METERS_PER_MILE = 1609.344
MAX_SNAP_METERS = 40_000  # a "location" this far from any road is not usable

_session = requests.Session()


@dataclass(frozen=True)
class Route:
    distance_miles: float
    duration_hours: float
    samples: list  # [(lat, lon, mile_marker)] about one per mile
    geometry: list  # simplified [(lat, lon)] for the map


def get_route(start, finish, calls):
    """Driving route between two Locations. Cached, so repeats cost no API call."""
    key = f"route:{start.lat:.4f},{start.lon:.4f};{finish.lat:.4f},{finish.lon:.4f}"
    route = cache.get(key)
    if route is None:
        calls["routing"] += 1
        route = _request_route(start, finish)
        cache.set(key, route)
    return route


def _request_route(start, finish):
    url = (
        f"{settings.ROUTING_BASE_URL}/route/v1/driving/"
        f"{start.lon:.6f},{start.lat:.6f};{finish.lon:.6f},{finish.lat:.6f}"
    )
    params = {
        "overview": "full",
        "geometries": "polyline6",
        "steps": "false",
        "alternatives": "false",
    }
    try:
        response = _session.get(
            url,
            params=params,
            headers={"User-Agent": settings.HTTP_USER_AGENT},
            timeout=(5, 20),
        )
    except requests.Timeout as exc:
        raise UpstreamTimeout("The routing service did not answer in time.") from exc
    except requests.RequestException as exc:
        raise UpstreamError("Could not reach the routing service.") from exc

    if response.status_code == 429:
        raise UpstreamBusy("The routing service is rate limiting us; retry shortly.")
    try:
        body = response.json()
        code = body.get("code")
    except (ValueError, AttributeError) as exc:
        raise UpstreamError("The routing service sent an unreadable answer.") from exc

    if code in {"NoRoute", "NoSegment"}:
        raise NoRouteFound("No driving route exists between these two locations.")
    if response.status_code != 200 or code != "Ok":
        raise UpstreamError(f"The routing service failed (HTTP {response.status_code}).")

    try:
        if any(w.get("distance", 0) > MAX_SNAP_METERS for w in body.get("waypoints", [])):
            raise NoRouteFound("A location is too far from any road.")
        data = body["routes"][0]
        points = decode_polyline(data["geometry"])
        miles = data["distance"] / METERS_PER_MILE
        hours = data["duration"] / 3600
    except (KeyError, IndexError, TypeError) as exc:
        raise UpstreamError("The routing service answer was incomplete.") from exc

    return Route(
        distance_miles=miles,
        duration_hours=hours,
        samples=sample_route(points, miles),
        geometry=simplify(points),
    )
