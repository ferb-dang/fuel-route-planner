"""Fuel-stop optimizer. Pure Python: no Django, no I/O, no third-party packages.

Minimises  fuel money + stop_penalty * number_of_stops.

Key fact: when leaving one stop for the next, only two purchases make sense.
  * next stop is cheaper     -> buy just enough to arrive there empty
  * next stop is not cheaper -> fill the tank
So the plan is a shortest path through the stations, solved from the far end.
With stop_penalty=0 it is the mathematically cheapest plan.

Starting empty (start_fuel_gallons=0): the first purchase is at the cheapest
station within `origin_window` miles of the start (else the first station on the
route) and includes the fuel burnt to get there, so every gallon used is paid.
"""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import groupby
from math import inf
from typing import Any, Iterable


@dataclass(frozen=True)
class Candidate:
    mile_marker: float  # miles from the start, measured along the route
    price: float  # USD per gallon
    ref: Any = None  # handed back untouched (station record, lat/lon, ...)


@dataclass(frozen=True)
class FuelStop:
    mile_marker: float
    price: float
    gallons: float
    cost: float
    ref: Any = None


@dataclass(frozen=True)
class FuelPlan:
    stops: list[FuelStop]
    total_gallons: float  # gallons bought
    total_cost: float  # USD spent on fuel (the stop penalty is not money spent)


class InfeasibleRouteError(ValueError):
    def __init__(self, empty_at: float, next_mile: float):
        self.empty_at, self.next_mile = empty_at, next_mile
        super().__init__(
            f"Route is not drivable: fuel runs out at mile {empty_at:.0f} and there is "
            f"no station to refill at before mile {next_mile:.0f}."
        )


def plan_fuel_stops(
    total_miles: float,
    candidates: Iterable[Candidate],
    *,
    max_range: float = 500.0,
    mpg: float = 10.0,
    start_fuel_gallons: float = 0.0,
    stop_penalty: float = 2.0,
    origin_window: float = 50.0,
) -> FuelPlan:
    """Choose where to refuel and how much to buy.

    Raises InfeasibleRouteError if a gap between stations exceeds the range.
    """
    if max_range <= 0 or mpg <= 0 or total_miles < 0 or stop_penalty < 0:
        raise ValueError("max_range and mpg must be > 0; distance and penalty >= 0")
    if not 0 <= start_fuel_gallons <= max_range / mpg:
        raise ValueError("start_fuel_gallons must be between 0 and the tank size")

    free_miles = start_fuel_gallons * mpg
    if total_miles <= free_miles:
        return FuelPlan([], 0.0, 0.0)

    # Sorted along the route; of several stations at one mile keep the cheapest.
    ordered = sorted(candidates, key=lambda c: (c.mile_marker, c.price))
    stations = [next(g) for _, g in groupby(ordered, key=lambda c: c.mile_marker)]

    empty_start = free_miles == 0
    if empty_start:
        if not stations or stations[0].mile_marker > max_range:
            next_mile = stations[0].mile_marker if stations else total_miles
            raise InfeasibleRouteError(0, next_mile)
        near = [i for i, s in enumerate(stations) if s.mile_marker <= origin_window]
        origin = min(near, key=lambda i: stations[i].price, default=0)
        stations = stations[origin:]  # anything skipped costs more than the origin

    # Fail early, with a useful message, if some gap cannot be crossed.
    reach = stations[0].mile_marker + max_range if empty_start else free_miles
    for s in stations:
        if s.mile_marker > reach:
            break
        reach = max(reach, s.mile_marker + max_range)
    if reach < total_miles:
        next_mile = next((s.mile_marker for s in stations if s.mile_marker > reach),
                         total_miles)
        raise InfeasibleRouteError(reach, next_mile)

    pos = [s.mile_marker for s in stations]
    rate = [s.price / mpg for s in stations]  # USD per mile
    per_stop = stop_penalty + 1e-9  # equal cost -> prefer fewer stops

    # For each station, the best ways to leave it (filled from the far end):
    fill = [(inf, ())] * len(stations)  # fill the tank, or drive to the finish
    jump = [[]] * len(stations)  # jump[i][k]: best of cheaper stations k, k+1, ...
    jump_pos = [[]] * len(stations)

    def solve(i, paid):
        """Cheapest (cost, next_state) from a stop at i when miles [0, paid]
        are already bought. next_state is (station, paid) or () at the finish."""
        value, nxt = min(fill[i], jump[i][bisect_left(jump_pos[i], paid)])
        return value - rate[i] * paid + per_stop, nxt

    for i in range(len(stations) - 1, -1, -1):
        full = pos[i] + max_range  # furthest mile a full tank from here covers
        best_fill = (rate[i] * total_miles, ()) if full >= total_miles else (inf, ())
        cheaper = []
        for j in range(i + 1, bisect_right(pos, full)):
            if pos[j] >= total_miles:
                break
            if rate[j] < rate[i]:  # buy just enough to reach j
                value = rate[i] * pos[j] + solve(j, pos[j])[0]
                cheaper.append((pos[j], (value, (j, pos[j]))))
            elif full < total_miles:  # fill up, then carry on to j
                value = rate[i] * full + solve(j, full)[0]
                best_fill = min(best_fill, (value, (j, full)))
        fill[i] = best_fill
        jump_pos[i] = [p for p, _ in cheaper]
        suffix = [(inf, ())]
        for _, option in reversed(cheaper):
            suffix.append(min(suffix[-1], option))
        jump[i] = suffix[::-1]

    if empty_start:
        state = (0, 0.0)
    else:  # first stop: the best station reachable on the fuel already in the tank
        reachable = range(bisect_right(pos, free_miles))
        state = min(((i, free_miles) for i in reachable), key=lambda s: solve(*s)[0])

    stops = []
    while state:
        i, paid = state
        state = solve(i, paid)[1]
        miles = (state[1] if state else total_miles) - paid
        if miles > 1e-9:
            gallons = miles / mpg
            stops.append(FuelStop(pos[i], stations[i].price, gallons,
                                  gallons * stations[i].price, stations[i].ref))
    return FuelPlan(stops, sum(s.gallons for s in stops), sum(s.cost for s in stops))
