from django.test import SimpleTestCase, override_settings

from trips.services.errors import LocationNotFound, LocationOutsideUSA
from trips.services.places import place_key, resolve


@override_settings(GEOCODER_URL="")
class ResolveTests(SimpleTestCase):
    def resolve(self, query):
        calls = {"geocoding": 0}
        location = resolve(query, calls)
        self.assertEqual(calls["geocoding"], 0, "offline lookups must not call out")
        return location

    def test_city_and_state_in_several_spellings(self):
        expected = self.resolve("St. Louis, MO")
        for query in ("Saint Louis, Missouri", "st louis mo", "St Louis, MO, USA"):
            found = self.resolve(query)
            self.assertEqual((found.lat, found.lon), (expected.lat, expected.lon), query)

    def test_new_york_is_the_city(self):
        location = self.resolve("New York, NY")
        self.assertAlmostEqual(location.lat, 40.71, places=1)
        self.assertAlmostEqual(location.lon, -74.0, places=1)

    def test_coordinates(self):
        location = self.resolve("41.8781, -87.6298")
        self.assertEqual(location.source, "coordinates")
        self.assertIn("IL", location.label)

    def test_coordinates_are_labelled_with_the_official_name(self):
        self.assertEqual(self.resolve("39.7392,-104.9903").label, "near Denver, CO")
        self.assertEqual(self.resolve("40.71427,-74.00597").label, "near New York, NY")

    def test_state_names_without_a_comma(self):
        for query, state in (("Charleston West Virginia", "WV"), ("Santa Fe New Mexico", "NM")):
            self.assertTrue(self.resolve(query).label.endswith(state), query)

    def test_outside_the_usa(self):
        for query in ("Toronto, ON", "Toronto, Canada", "Toronto Canada", "51.5072, -0.1276", "19.43, -99.13"):
            with self.assertRaises(LocationOutsideUSA, msg=query):
                self.resolve(query)

    def test_unknown_place(self):
        with self.assertRaises(LocationNotFound):
            self.resolve("Zzyzzx Nowhere, TX")

    def test_place_key(self):
        self.assertEqual(place_key("Mc Calla"), place_key("McCalla"))
        self.assertEqual(place_key("S Coffeyville"), place_key("South Coffeyville"))
        self.assertEqual(place_key("Ft. Worth"), place_key("Fort Worth"))
