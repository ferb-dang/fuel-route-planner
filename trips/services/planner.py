"""Puts the pieces together: locations -> route -> stations -> fuel plan."""

from time import perf_counter

from django.conf import settings

from .errors import RouteNotDrivable
from .geo import approx_miles
from .optimizer import Candidate, InfeasibleRouteError, plan_fuel_stops
from .places import resolve
from .routing import get_route
from .stations import StationMatch, origin_station, stations_along_route


def plan_trip(start_query, finish_query, *, stop_penalty, start_fuel_gallons=0.0):
    started = perf_counter()
    calls = {"routing": 0, "geocoding": 0}
    start = resolve(start_query, calls)
    finish = resolve(finish_query, calls)
    route = get_route(start, finish, calls)

    plan, warnings = _plan_fuel(route, start, stop_penalty, start_fuel_gallons)
    stops, bought, listed = [], 0.0, 0.0
    for order, stop in enumerate(plan.stops, 1):
        bought += stop.gallons
        gallons = round(round(bought, 2) - listed, 2)  # rows add up to the total
        listed = round(bought, 2)
        stops.append(_describe(order, stop, gallons, start_fuel_gallons))

    max_range, mpg = settings.VEHICLE_MAX_RANGE_MILES, settings.VEHICLE_MPG
    return {
        "start": _location(start),
        "finish": _location(finish),
        "summary": {
            "distance_miles": round(route.distance_miles, 1),
            "duration_hours": round(route.duration_hours, 1),
            "fuel_used_gallons": round(route.distance_miles / mpg, 2),
            "fuel_bought_gallons": round(sum(s["gallons"] for s in stops), 2),
            # summed from the rounded rows so the figures always add up
            "total_fuel_cost_usd": round(sum(s["cost_usd"] for s in stops), 2),
            "number_of_stops": len(stops),
        },
        "fuel_stops": stops,
        "vehicle": {
            "max_range_miles": max_range,
            "miles_per_gallon": mpg,
            "tank_gallons": max_range / mpg,
            "start_fuel_gallons": start_fuel_gallons,
        },
        "assumptions": [
            _fuel_assumption(start_fuel_gallons),
            "Station positions are the centre of their town.",
            f"Each stop is weighted as ${stop_penalty:g} when choosing, to avoid tiny "
            "top-ups. That amount is not part of the total.",
        ],
        "warnings": warnings,
        "meta": {
            "routing_api_calls": calls["routing"],
            "geocoding_api_calls": calls["geocoding"],
            "processing_ms": round((perf_counter() - started) * 1000),
        },
        "route": {
            "geometry": {
                "type": "LineString",
                "coordinates": [[round(lon, 5), round(lat, 5)] for lat, lon in route.geometry],
            }
        },
    }


def _fuel_assumption(start_fuel_gallons):
    if start_fuel_gallons:
        return (
            f"The trip starts with {start_fuel_gallons:g} gallons in the tank; "
            "only fuel bought on the way is in the total."
        )
    return (
        "The trip starts with an empty tank, so every gallon is in the total. The first "
        "purchase includes fuel used to reach that station and can exceed the tank size."
    )


def _plan_fuel(route, start, stop_penalty, start_fuel_gallons):
    """Run the optimizer, widening the station search if the narrow one fails."""
    radii = (settings.CORRIDOR_MILES, settings.CORRIDOR_FALLBACK_MILES)
    for radius in radii:
        warnings = []
        matches = stations_along_route(route.samples, radius)
        if radius != radii[0]:
            warnings.append(f"Few stations on this route: searched within {radius} miles.")

        # The tank must be able to reach a first station; if not, fill at the start.
        free_miles = start_fuel_gallons * settings.VEHICLE_MPG
        first_reach = free_miles or settings.ORIGIN_WINDOW_MILES
        if route.distance_miles > free_miles and not any(
            m.mile_marker <= first_reach for m in matches
        ):
            origin, warning = _estimated_origin(start, matches)
            matches.append(origin)
            warnings.append(warning)

        try:
            plan = plan_fuel_stops(
                route.distance_miles,
                [Candidate(m.mile_marker, m.station.price, m) for m in matches],
                max_range=settings.VEHICLE_MAX_RANGE_MILES,
                mpg=settings.VEHICLE_MPG,
                start_fuel_gallons=start_fuel_gallons,
                stop_penalty=stop_penalty,
                origin_window=settings.ORIGIN_WINDOW_MILES,
            )
            return plan, warnings
        except InfeasibleRouteError as exc:
            error = exc
    raise RouteNotDrivable(str(error)) from error


def _estimated_origin(start, matches):
    """(stand-in station at mile 0, warning) for when the tank cannot reach a station."""
    point = (start.lat, start.lon)
    ahead = [m for m in matches if m.mile_marker <= settings.ORIGIN_WINDOW_MILES]
    if ahead:
        first = min(ahead, key=lambda m: m.station.price)
        station = first.station
        away = approx_miles(point, (station.lat, station.lon))
        warning = (
            f"The starting fuel does not reach {station.city}, {station.state} (mile "
            f"{first.mile_marker:.0f}): a fill at the start is priced from that station."
        )
    else:
        station, away = origin_station(point, settings.ORIGIN_WINDOW_MILES)
        if away > settings.ORIGIN_ESTIMATE_MAX_MILES:
            raise RouteNotDrivable(
                f"No listed fuel station within {settings.ORIGIN_ESTIMATE_MAX_MILES} miles "
                "of the start."
            )
        warning = (
            "No listed station on the route near the start: the first fill is priced "
            f"at {station.city}, {station.state}, {away:.0f} miles from the start."
        )
    return StationMatch(station, 0.0, away, estimated_origin=True), warning


def _location(location):
    return {
        "query": location.query,
        "resolved_as": location.label,
        "lat": round(location.lat, 5),
        "lon": round(location.lon, 5),
        "source": location.source,
    }


def _describe(order, stop, gallons, start_fuel_gallons):
    match = stop.ref
    station = match.station
    described = {
        "order": order,
        "station_id": station.opis_id,
        "name": station.name,
        "address": station.address,
        "city": station.city,
        "state": station.state,
        "lat": station.lat,
        "lon": station.lon,
        "mile_marker": round(match.mile_marker, 1),
        "approx_miles_off_route": round(match.off_route_miles, 1),
        "price_per_gallon": stop.price,
        "gallons": gallons,
        "cost_usd": round(gallons * stop.price, 2),
        "price_is_estimated": match.estimated_origin,
    }
    if match.estimated_origin:
        described["note"] = "Estimated price for the fill at the start point."
    elif order == 1 and match.mile_marker > 0 and not start_fuel_gallons:
        described["note"] = "Includes the fuel used to reach this first station."
    return described
