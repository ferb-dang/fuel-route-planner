import logging
from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIClient

from .helpers import fake_response, osrm_response, straight_line

CHICAGO = (41.85003, -87.65005)
DALLAS = (32.78306, -96.80667)
URL = "/api/route/"
TRIP = {"start": "Chicago, IL", "finish": "Dallas, TX"}


@override_settings(GEOCODER_URL="")
class RouteApiTests(SimpleTestCase):
    client_class = APIClient

    def setUp(self):
        cache.clear()
        for name in ("django", "trips"):  # error cases would fill the test output
            quiet = mock.patch.object(logging.getLogger(name), "handlers", [logging.NullHandler()])
            quiet.start()
            self.addCleanup(quiet.stop)
        patcher = mock.patch("trips.services.routing._session.get")
        self.osrm = patcher.start()
        self.addCleanup(patcher.stop)
        self.osrm.return_value = osrm_response(straight_line(CHICAGO, DALLAS), miles=967)

    def test_plan_has_route_stops_total_and_map(self):
        response = self.client.get(URL, TRIP)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        summary = data["summary"]
        self.assertEqual(summary["distance_miles"], 967)
        self.assertAlmostEqual(summary["fuel_bought_gallons"], 96.7, delta=0.1)
        self.assertAlmostEqual(
            summary["total_fuel_cost_usd"], sum(s["cost_usd"] for s in data["fuel_stops"]), 2
        )
        self.assertEqual(data["route"]["geometry"]["type"], "LineString")
        self.assertIn("/api/route/map/?start=Chicago", data["map_url"])
        miles = [s["mile_marker"] for s in data["fuel_stops"]]
        self.assertEqual(miles, sorted(miles))

    def test_one_routing_call_then_cached_for_repeat_and_map(self):
        first = self.client.get(URL, TRIP).json()
        second = self.client.get(URL, TRIP).json()
        page = self.client.get(f"{URL}map/", TRIP)
        self.assertEqual(self.osrm.call_count, 1)
        self.assertEqual(first["meta"]["routing_api_calls"], 1)
        self.assertEqual(second["meta"]["routing_api_calls"], 0)
        self.assertContains(page, "trip-data")
        self.assertEqual(page["Referrer-Policy"], "strict-origin-when-cross-origin")

    def test_post_json_without_geometry(self):
        response = self.client.post(URL, {**TRIP, "include_geometry": False}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("route", response.json())

    def test_full_tank_at_the_start_costs_less(self):
        empty = self.client.get(URL, TRIP).json()["summary"]
        full = self.client.get(URL, {**TRIP, "start_fuel_gallons": 50}).json()["summary"]
        self.assertAlmostEqual(full["fuel_bought_gallons"], 46.7, delta=0.1)
        self.assertLess(full["total_fuel_cost_usd"], empty["total_fuel_cost_usd"])

    def test_bad_input(self):
        for params in ({}, {"start": "Chicago, IL"}, {**TRIP, "start_fuel_gallons": 80},
                       {**TRIP, "stop_penalty": -1}):
            self.assertEqual(self.client.get(URL, params).status_code, 400, params)
        self.osrm.assert_not_called()

    def test_location_errors_do_not_call_the_router(self):
        response = self.client.get(URL, {**TRIP, "finish": "Toronto, ON"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], "location_outside_usa")
        self.osrm.assert_not_called()

    def test_router_failures(self):
        cases = [
            (fake_response(400, {"code": "NoRoute"}), 422),
            (fake_response(429, {}), 503),
            (fake_response(500, None), 502),
            (requests.Timeout(), 504),
            (requests.ConnectionError(), 502),
        ]
        for outcome, expected in cases:
            cache.clear()
            self.osrm.side_effect = [outcome]
            with self.assertLogs("django.request"):
                response = self.client.get(URL, TRIP)
            self.assertEqual(response.status_code, expected, outcome)

    def test_gap_longer_than_the_range_is_reported(self):
        # 2000 road miles squeezed onto a line with no stations for most of it
        self.osrm.return_value = osrm_response([CHICAGO, (44.0, -40.0)], miles=2000)
        with self.assertLogs("django.request"):
            response = self.client.get(URL, TRIP)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"]["code"], "not_enough_fuel_stations")

    def test_a_little_starting_fuel_never_breaks_a_working_trip(self):
        for gallons in (0, 0.1, 1, 5, 20):
            response = self.client.get(URL, {**TRIP, "start_fuel_gallons": gallons})
            self.assertEqual(response.status_code, 200, gallons)

    def test_gallons_bought_match_gallons_used_from_empty(self):
        summary = self.client.get(URL, TRIP).json()["summary"]
        self.assertEqual(summary["fuel_bought_gallons"], summary["fuel_used_gallons"])

    def test_notes_and_rows_are_honest(self):
        data = self.client.get(URL, {**TRIP, "start_fuel_gallons": 50}).json()
        self.assertFalse([s for s in data["fuel_stops"] if "note" in s])
        for stop in data["fuel_stops"]:
            self.assertEqual(stop["cost_usd"], round(stop["gallons"] * stop["price_per_gallon"], 2))

    def test_no_station_anywhere_near_the_start_is_an_error(self):
        honolulu, kailua = (21.30694, -157.85833), (21.40222, -157.73944)
        self.osrm.return_value = osrm_response(straight_line(honolulu, kailua), miles=12)
        with self.assertLogs("django.request"):
            response = self.client.get(URL, {"start": "Honolulu, HI", "finish": "Kailua, HI"})
        self.assertEqual(response.status_code, 422)

    def test_map_page_names_the_wrong_field(self):
        with self.assertLogs("django.request"):
            page = self.client.get(f"{URL}map/", {**TRIP, "start_fuel_gallons": 80})
        self.assertContains(page, "start_fuel_gallons", status_code=400)
