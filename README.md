# Fuel Route API

Give it a start and a finish in the USA. It returns the driving route on a map,
the cheapest places to refuel along the way, and the total money spent on fuel.

- Django 6.1 + Django REST framework, Python 3.12+
- Routing: [OSRM](https://project-osrm.org) public server (free, no key)
- **One** routing call per new trip. `City, ST` and `lat,lon` need no other
  external call; a street address or ZIP adds one geocoder call for that end.
  A repeated trip makes no calls (the cache is per server process)
- No database

## Run it

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python manage.py runserver
```

Then open
<http://127.0.0.1:8000/api/route/map/?start=New%20York,%20NY&finish=Los%20Angeles,%20CA>.

Tests (no network needed): `python manage.py test trips`

A Postman collection is in [`postman/`](postman/fuel-route.postman_collection.json).

## API

### `GET /api/route/` or `POST /api/route/`

| Field | Required | Meaning |
|---|---|---|
| `start`, `finish` | yes | `City, ST`, `City, State name` or `lat,lon`. Street addresses and ZIP codes go to the fallback geocoder. |
| `start_fuel_gallons` | no | Fuel already in the tank (0–50). Default `0`. |
| `stop_penalty` | no | Weight of one stop in dollars. Default `2`. `0` = strictly cheapest. |
| `include_geometry` | no | `false` leaves the route line out of the response. |

```bash
curl "http://127.0.0.1:8000/api/route/?start=Chicago,%20IL&finish=Dallas,%20TX&include_geometry=false"
```

The response holds `summary` (distance, gallons, `total_fuel_cost_usd`, number of
stops), `fuel_stops` (station, price, gallons, cost, mile marker), `assumptions`,
`warnings`, `meta` (external calls made, processing time), `map_url` and the route
as a GeoJSON `LineString`.

### `GET /api/route/map/?start=...&finish=...`

The same plan drawn with Leaflet and OpenStreetMap tiles. It reuses the cached
route, so it does not call the routing API again.

### Errors

| Status | `error.code` | When |
|---|---|---|
| 400 | field errors, `location_not_found`, `location_outside_usa` | bad input |
| 422 | `no_route`, `not_enough_fuel_stations` | cannot be driven with the listed stations |
| 502 / 503 / 504 | `upstream_*` | the free service failed, throttled us or timed out |

## How it works

```
"City, ST" ──offline gazetteer──► lat/lon
                                     │
                          one OSRM call (cached)
                                     │
        route sampled every mile ──► stations within 10 miles (grid lookup)
                                     │  (25 miles if 10 are not enough, with a warning)
                                     │
                          optimizer (dynamic programming)
                                     │
                          JSON + GeoJSON + Leaflet map
```

| File | Job |
|---|---|
| `trips/services/places.py` | location text → coordinates |
| `trips/services/routing.py` | the OSRM call, cache, errors |
| `trips/services/stations.py` | price list, stations along the route |
| `trips/services/optimizer.py` | where to stop and how much to buy (pure Python) |
| `trips/services/planner.py` | ties the steps together |

**Why it is fast.** The price list has no coordinates. They are computed once
(`manage.py build_data`) and committed, so no geocoding happens per request.
Data is loaded at server start. For a coast-to-coast trip the local work is well
under half a second; the rest is waiting for OSRM. A repeated trip is served from
cache in milliseconds.

**The optimizer.** When you leave a stop, only two purchases make sense: if the
next stop is cheaper, buy just enough to reach it; otherwise fill the tank. That
turns the problem into a shortest path through the stations. A small penalty per
stop avoids plans such as "pull over and buy 0.4 gallons". The tests compare the
result with a brute-force search on thousands of random routes.

## Assumptions and limits

- The vehicle starts with an empty tank (unless `start_fuel_gallons` is given), so
  every gallon of the trip is paid for and included in the total.
- The first fill is at the cheapest listed station on the route within 50 miles.
  If the route has none, it is priced from the cheapest station within 50 miles of
  the start, else the nearest one (up to 300 miles), and a warning says so.
- The "inside the USA" check for `lat,lon` input is approximate, so points just
  across the Canadian or Mexican border may be accepted.
- Stations are placed at the centre of their town, not at the highway exit, so
  mile markers and off-route distances are approximate. Detour miles are not added.
- No fuel reserve: a leg may arrive with the tank nearly empty.
- A station listed several times gets the median of its prices. Canadian rows are
  ignored.
- The price list has no stations in much of California. Some west-coast trips
  (for example Los Angeles → Seattle) therefore have a gap longer than 500 miles,
  and the API says so instead of inventing a price.
- The public OSRM and Nominatim servers are for light use (about 1 request per
  second). Set `ROUTING_BASE_URL` / `GEOCODER_URL` to use your own.

## Configuration

All optional for local use: `DJANGO_DEBUG`, `DJANGO_SECRET_KEY` (required when
debug is off), `DJANGO_ALLOWED_HOSTS`, `ROUTING_BASE_URL`, `GEOCODER_URL` (empty
string disables the fallback), `HTTP_USER_AGENT`.

## Data and credits

- Fuel prices: the file supplied with the assignment (`data/fuel-prices.csv`).
- Place coordinates (`data/station_places.csv`, `data/us_places.tsv.gz`) contain
  data from [GeoNames](https://www.geonames.org), licensed under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); filtered and reformatted.
- Routing by OSRM, map data © OpenStreetMap contributors.
