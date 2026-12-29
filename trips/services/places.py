"""Turn what the user typed into coordinates.

Order: "lat,lon" -> offline "City, ST" lookup -> (optional) online geocoder.
The offline gazetteer means the normal request needs no geocoding API call.
"""

import gzip
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

import requests
from django.conf import settings
from django.core.cache import cache

from .errors import (
    LocationNotFound,
    LocationOutsideUSA,
    UpstreamBusy,
    UpstreamError,
    UpstreamTimeout,
)
from .geo import approx_miles

STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip
US_STATES = frozenset(STATE_NAMES)
CANADIAN_PROVINCES = frozenset("AB BC MB NB NL NS NT NU ON PE QC SK YT".split())
# "Toronto, Canada" must not be handed to the geocoder, which only searches the USA.
FOREIGN_NAMES = frozenset(
    "canada mexico england uk unitedkingdom france ontario quebec britishcolumbia "
    "alberta manitoba saskatchewan novascotia newbrunswick can".split()
)
US_PREFIXES = frozenset({"la", "little", "new"})  # La Canada, Little Canada, New England

ABBREVIATIONS = {"st": "saint", "ste": "sainte", "mt": "mount", "ft": "fort"}
DIRECTIONS = {"n": "north", "s": "south", "e": "east", "w": "west"}

COORDINATES = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$")
COUNTRY_SUFFIX = re.compile(r"[,\s]+(usa|u\.s\.a\.|us|united states( of america)?)\s*$", re.I)

# Rough boxes (lat_min, lat_max, lon_min, lon_max): lower 48, Alaska, Hawaii.
US_BOXES = ((24.4, 49.4, -125.0, -66.9), (51.0, 71.5, -180.0, -129.9), (18.9, 22.3, -160.3, -154.7))


@dataclass(frozen=True)
class Location:
    query: str
    label: str
    lat: float
    lon: float
    source: str  # "coordinates", "gazetteer" or "geocoder"


def place_key(name):
    """'St. Louis' -> 'saintlouis', 'S Coffeyville' -> 'southcoffeyville'."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[.'`]", "", text)
    tokens = re.sub(r"[^a-z0-9]+", " ", text).split()
    if len(tokens) > 1 and tokens[0] in DIRECTIONS:
        tokens[0] = DIRECTIONS[tokens[0]]
    return "".join(ABBREVIATIONS.get(token, token) for token in tokens)


def place_key_words(text):
    return re.findall(r"[a-z]+", text.lower())


STATE_BY_NAME = {place_key(name): code for code, name in STATE_NAMES.items()}


@lru_cache(maxsize=1)
def load_places():
    """{(place_key, state): (name, lat, lon)} for every US populated place."""
    places = {}
    with gzip.open(settings.US_PLACES_GZ, "rt", encoding="utf-8") as handle:
        for line in handle:
            state, name, lat, lon, _population = line.rstrip("\n").split("\t")
            places[(place_key(name), state)] = (name, float(lat), float(lon))
    return places


def split_city_state(text):
    """('Chicago', 'IL') from 'Chicago, IL', 'Chicago, Illinois' or 'Chicago IL'."""
    if "," in text:
        city, _, state = text.rpartition(",")
        options = [(city, state)]
    else:  # state names can be up to three words: "Charleston West Virginia"
        words = text.split()
        options = [(" ".join(words[:-n]), " ".join(words[-n:])) for n in (3, 2, 1)]
    for city, state in options:
        city, state = city.strip(), state.strip()
        if not city or not state:
            continue
        code = state.upper().replace(".", "")
        if code not in US_STATES and code not in CANADIAN_PROVINCES:
            code = STATE_BY_NAME.get(place_key(state))
        if code:
            return city, code
    return None


def resolve(query, calls):
    """Location for a user's text, or raise a TripError explaining why not."""
    text = COUNTRY_SUFFIX.sub("", query.strip())

    match = COORDINATES.match(text)
    if match:
        return _from_coordinates(query, float(match[1]), float(match[2]))

    if "," in text and place_key(text.rpartition(",")[2]) in FOREIGN_NAMES:
        raise LocationOutsideUSA(f"'{query}' is not in the USA.")

    parts = split_city_state(text)
    if parts:
        city, state = parts
        if state in CANADIAN_PROVINCES:
            raise LocationOutsideUSA(f"'{query}' is not in the USA.")
        found = load_places().get((place_key(city), state))
        if found:
            name, lat, lon = found
            return Location(query, f"{name}, {state}", lat, lon, "gazetteer")

    words = place_key_words(text)
    if not parts and len(words) > 1 and words[-1] in FOREIGN_NAMES and words[-2] not in US_PREFIXES:
        raise LocationOutsideUSA(f"'{query}' is not in the USA.")

    if settings.GEOCODER_URL:
        return _from_geocoder(query, calls)
    raise LocationNotFound(f"Unknown location '{query}'. Use 'City, ST' or 'lat,lon'.")


def _nearest_place(lat, lon):
    best = None
    for (_, state), (name, place_lat, place_lon) in load_places().items():
        if abs(place_lat - lat) < 1 and abs(place_lon - lon) < 2:
            miles = approx_miles((lat, lon), (place_lat, place_lon))
            if best is None or miles < best[0]:
                best = (miles, f"{name}, {state}")
    return best


def _from_coordinates(query, lat, lon):
    inside = any(a <= lat <= b and c <= lon <= d for a, b, c, d in US_BOXES)
    nearest = _nearest_place(lat, lon) if inside else None
    if nearest is None or nearest[0] > 50:
        raise LocationOutsideUSA(f"'{query}' is not in the USA (expected 'lat,lon').")
    return Location(query, f"near {nearest[1]}", lat, lon, "coordinates")


_geocoder_lock = threading.Lock()
_last_geocoder_call = 0.0


def _from_geocoder(query, calls):
    """Nominatim fallback for street addresses and ZIP codes (cached)."""
    global _last_geocoder_call
    key = "geocode:" + re.sub(r"\W+", "-", query.lower())
    cached = cache.get(key)
    if cached:
        return Location(query, *cached, source="geocoder")

    calls["geocoding"] += 1
    params = {"q": query, "countrycodes": "us", "format": "jsonv2", "limit": 1}
    with _geocoder_lock:  # the public server allows one request per second
        time.sleep(max(0.0, 1.0 - (time.monotonic() - _last_geocoder_call)))
        try:
            response = requests.get(
                settings.GEOCODER_URL,
                params=params,
                headers={"User-Agent": settings.HTTP_USER_AGENT},
                timeout=(5, 10),
            )
        except requests.Timeout as exc:
            raise UpstreamTimeout("The geocoding service did not answer in time.") from exc
        except requests.RequestException as exc:
            raise UpstreamError("Could not reach the geocoding service.") from exc
        finally:
            _last_geocoder_call = time.monotonic()

    if response.status_code == 429:
        raise UpstreamBusy("The geocoding service is rate limiting us; retry shortly.")
    try:
        response.raise_for_status()
        results = response.json()
        if not results:
            raise LocationNotFound(f"No place in the USA matches '{query}'.")
        found = (results[0]["display_name"], float(results[0]["lat"]), float(results[0]["lon"]))
    except (requests.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise UpstreamError("The geocoding service sent an unusable answer.") from exc
    cache.set(key, found)
    return Location(query, *found, source="geocoder")
