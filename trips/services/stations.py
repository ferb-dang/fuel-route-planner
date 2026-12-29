"""Fuel stations from the price list, and which of them lie along a route."""

import csv
from collections import defaultdict
from dataclasses import dataclass
from functools import lru_cache
from math import ceil, cos, floor, radians
from statistics import median

from django.conf import settings

from .geo import MILES_PER_DEG_LAT, MILES_PER_DEG_LON_EQUATOR, approx_miles
from .places import US_STATES

CELL_DEGREES = 0.25


@dataclass(frozen=True)
class Station:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    price: float  # USD per gallon
    lat: float
    lon: float


@dataclass(frozen=True)
class StationMatch:
    station: Station
    mile_marker: float
    off_route_miles: float
    estimated_origin: bool = False


@lru_cache(maxsize=1)
def load_stations():
    """US stations with coordinates. A station listed twice gets its median price."""
    with open(settings.STATION_PLACES_CSV, newline="", encoding="utf-8") as handle:
        coordinates = {
            (row["city"], row["state"]): (float(row["lat"]), float(row["lon"]))
            for row in csv.DictReader(handle)
        }

    rows_by_id = defaultdict(list)
    with open(settings.FUEL_PRICES_CSV, newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if row["State"].strip() in US_STATES:
                rows_by_id[int(row["OPIS Truckstop ID"])].append(row)

    stations = []
    for opis_id, rows in rows_by_id.items():
        first = rows[0]
        city, state = first["City"].strip(), first["State"].strip()
        if (city, state) not in coordinates:
            continue  # new town in the price list: re-run `manage.py build_data`
        lat, lon = coordinates[(city, state)]
        stations.append(
            Station(
                opis_id=opis_id,
                name=first["Truckstop Name"].strip(),
                address=" ".join(first["Address"].split()),
                city=city,
                state=state,
                price=round(median(float(r["Retail Price"]) for r in rows), 4),
                lat=lat,
                lon=lon,
            )
        )
    return tuple(stations)


def stations_along_route(samples, radius_miles, stations=None):
    """Stations within `radius_miles` of the route, with their mile markers.

    `samples` are (lat, lon, mile) about one mile apart. They are put in a grid
    so each station is only compared with the samples near it.
    """
    stations = load_stations() if stations is None else stations
    grid = defaultdict(list)
    for sample in samples:
        grid[(floor(sample[0] / CELL_DEGREES), floor(sample[1] / CELL_DEGREES))].append(sample)

    lat_span = ceil(radius_miles / MILES_PER_DEG_LAT / CELL_DEGREES)
    nearest = {}  # (lat, lon) -> (distance, mile); many stations share a town
    matches = []
    for station in stations:
        point = (station.lat, station.lon)
        if point not in nearest:
            miles_per_deg_lon = MILES_PER_DEG_LON_EQUATOR * cos(radians(station.lat))
            lon_span = ceil(radius_miles / miles_per_deg_lon / CELL_DEGREES)
            row, column = floor(station.lat / CELL_DEGREES), floor(station.lon / CELL_DEGREES)
            best = None
            for r in range(row - lat_span, row + lat_span + 1):
                for c in range(column - lon_span, column + lon_span + 1):
                    for lat, lon, mile in grid.get((r, c), ()):
                        distance = approx_miles(point, (lat, lon))
                        if distance <= radius_miles and (best is None or distance < best[0]):
                            best = (distance, mile)
            nearest[point] = best
        if nearest[point]:
            distance, mile = nearest[point]
            matches.append(StationMatch(station, mile_marker=mile, off_route_miles=distance))
    return matches


def origin_station(point, window_miles):
    """(station, miles): the cheapest within `window_miles`, else the nearest."""
    distances = [(s, approx_miles(point, (s.lat, s.lon))) for s in load_stations()]
    nearby = [pair for pair in distances if pair[1] <= window_miles]
    if nearby:
        return min(nearby, key=lambda pair: (pair[0].price, pair[1]))
    return min(distances, key=lambda pair: (pair[1], pair[0].price))
