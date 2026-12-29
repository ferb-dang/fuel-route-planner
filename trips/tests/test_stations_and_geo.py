from django.test import SimpleTestCase

from trips.services.geo import decode_polyline, haversine_miles, sample_route, simplify
from trips.services.stations import Station, load_stations, stations_along_route

from .helpers import encode_polyline, straight_line


def station(opis_id, lat, lon, price=3.0):
    return Station(opis_id, f"S{opis_id}", "I-80", "Town", "NE", price, lat, lon)


class GeoTests(SimpleTestCase):
    def test_polyline_round_trip(self):
        points = [(40.7128, -74.006), (34.0522, -118.2437), (25.7617, -80.1918)]
        for got, want in zip(decode_polyline(encode_polyline(points)), points):
            self.assertAlmostEqual(got[0], want[0], places=5)
            self.assertAlmostEqual(got[1], want[1], places=5)

    def test_samples_are_close_together_and_end_at_route_distance(self):
        samples = sample_route([(40.0, -100.0), (40.0, -98.0)], total_miles=110.0)
        self.assertEqual(samples[-1][2], 110.0)
        gaps = [b[2] - a[2] for a, b in zip(samples, samples[1:])]
        self.assertTrue(all(0 <= gap <= 1.6 for gap in gaps))

    def test_simplify_keeps_ends_and_corners(self):
        corner = straight_line((40, -100), (40, -99)) + straight_line((40, -99), (41, -99))
        result = simplify(corner)
        self.assertEqual(result, [(40, -100), (40, -99), (41, -99)])

    def test_haversine(self):
        miles = haversine_miles((40.7128, -74.006), (34.0522, -118.2437))
        self.assertAlmostEqual(miles, 2445, delta=10)


class StationTests(SimpleTestCase):
    def test_price_list_loads_us_stations_once_each(self):
        stations = load_stations()
        self.assertGreater(len(stations), 6000)
        self.assertEqual(len(stations), len({s.opis_id for s in stations}))
        self.assertNotIn("ON", {s.state for s in stations})

    def test_only_stations_near_the_route_are_returned_with_mile_markers(self):
        samples = sample_route(straight_line((41.0, -101.0), (41.0, -99.0)), 105.0)
        near, far = station(1, 41.05, -100.0), station(2, 41.5, -100.0)
        matches = stations_along_route(samples, 10, [near, far])
        self.assertEqual([m.station for m in matches], [near])
        self.assertAlmostEqual(matches[0].mile_marker, 52.5, delta=1.5)
        self.assertAlmostEqual(matches[0].off_route_miles, 3.45, delta=0.6)
