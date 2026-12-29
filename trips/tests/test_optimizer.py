import random
import unittest

from trips.services.optimizer import Candidate as C
from trips.services.optimizer import InfeasibleRouteError
from trips.services.optimizer import plan_fuel_stops as plan

# mpg=1 with integer miles keeps brute force exact: 1 mile == 1 gallon.


def brute_force(total, stations, tank, start=0, penalty=0):
    """Independent reference: DP over every whole-gallon tank level.
    Returns the least (fuel cost + penalty * stops), or None if infeasible."""
    level, here = {start: 0}, 0
    for mile, price in sorted(stations):
        if mile >= total:
            break
        level = {f - (mile - here): c for f, c in level.items() if f >= mile - here}
        here = mile
        for f, c in list(level.items()):
            for g in range(1, tank - f + 1):
                v = c + g * price + penalty
                level[f + g] = min(level.get(f + g, float("inf")), v)
    return min((c for f, c in level.items() if f >= total - here), default=None)


def random_case(rng):
    tank = rng.randint(10, 40)
    total = rng.randint(1, 150)
    miles = rng.sample(range(1, 150), rng.randint(3, 30))
    stations = [(0, rng.randint(1, 9))] + [(m, rng.randint(1, 9)) for m in miles]
    return total, stations, tank, rng.choice([0, 0, rng.randint(1, tank)])


class OptimizerTests(unittest.TestCase):
    def buys(self, result):
        return [(s.mile_marker, round(s.gallons, 6)) for s in result.stops]

    def test_buys_just_enough_to_reach_cheaper_fuel(self):
        r = plan(800, [C(0, 4.0), C(300, 3.0)], stop_penalty=0)
        self.assertEqual(self.buys(r), [(0, 30), (300, 50)])
        self.assertAlmostEqual(r.total_cost, 30 * 4 + 50 * 3)

    def test_fills_up_when_nothing_cheaper_is_ahead(self):
        r = plan(800, [C(0, 3.0), C(400, 4.0)])
        self.assertEqual(self.buys(r), [(0, 50), (400, 30)])

    def test_every_gallon_is_paid_when_starting_empty(self):
        r = plan(1200, [C(12, 3.0), C(450, 3.5), C(900, 3.2)])
        self.assertAlmostEqual(r.total_gallons, 120)

    def test_origin_is_cheapest_station_near_the_start(self):
        r = plan(100, [C(2, 4.0), C(30, 3.0), C(80, 3.5)])
        self.assertEqual(self.buys(r), [(30, 10)])

    def test_short_trip_with_station_at_the_far_end(self):
        self.assertEqual(self.buys(plan(5, [C(5, 3.0)])), [(5, 0.5)])

    def test_penalty_removes_splash_and_dash_stop(self):
        stations = [C(0, 3.00), C(495, 3.50), C(505, 3.49)]
        self.assertEqual(len(plan(900, stations, stop_penalty=0).stops), 3)
        self.assertEqual(len(plan(900, stations, stop_penalty=2).stops), 2)

    def test_range_boundary(self):
        self.assertEqual(len(plan(1000, [C(0, 3), C(500, 3)]).stops), 2)
        with self.assertRaises(InfeasibleRouteError) as ctx:
            plan(1001, [C(0, 3), C(501, 3)])
        self.assertEqual((ctx.exception.empty_at, ctx.exception.next_mile), (500, 501))

    def test_no_station(self):
        for stations in ([], [C(600, 3.0)]):
            with self.assertRaises(InfeasibleRouteError):
                plan(900, stations)

    def test_start_fuel(self):
        self.assertEqual(plan(400, [], start_fuel_gallons=40).stops, [])
        r = plan(600, [C(100, 3.0)], start_fuel_gallons=20)
        self.assertEqual(self.buys(r), [(100, 40)])
        with self.assertRaises(InfeasibleRouteError):
            plan(600, [C(250, 3.0)], start_fuel_gallons=20)

    def test_zero_distance(self):
        self.assertEqual(plan(0, []).total_cost, 0)

    def test_matches_brute_force(self):
        rng = random.Random(1)
        feasible = 0
        for _ in range(6000):
            total, stations, tank, start = random_case(rng)
            penalty = rng.choice([0, 0.5, 2, 5, 17])
            expected = brute_force(total, stations, tank, start, penalty)
            cands = [C(*s) for s in stations]
            kwargs = dict(max_range=tank, mpg=1, start_fuel_gallons=start,
                          stop_penalty=penalty, origin_window=0)
            if expected is None:
                with self.assertRaises(InfeasibleRouteError):
                    plan(total, cands, **kwargs)
                continue
            feasible += 1
            r = plan(total, cands, **kwargs)
            self.assertAlmostEqual(r.total_cost + penalty * len(r.stops), expected,
                                   places=5, msg=(total, stations, tank, start, penalty))
        self.assertGreater(feasible, 2000)

    def test_plans_are_drivable(self):
        rng = random.Random(2)
        for _ in range(1500):
            total = rng.uniform(1, 3000)
            stations = [C(rng.uniform(0, total), rng.uniform(2.7, 6.4))
                        for _ in range(rng.randint(1, 80))]
            start = rng.choice([0, rng.uniform(0, 50)])
            try:
                r = plan(total, stations, start_fuel_gallons=start)
            except InfeasibleRouteError:
                continue
            tank, here = start, 0.0
            for i, s in enumerate(r.stops):
                tank -= (s.mile_marker - here) / 10
                here = s.mile_marker
                # only the origin fill of an empty start may arrive "in debt"
                self.assertTrue(tank >= -1e-6 or (i == 0 and start == 0))
                tank += s.gallons
                self.assertLessEqual(tank, 50 + 1e-6)
            self.assertGreaterEqual(tank - (total - here) / 10, -1e-6)

    def test_rejects_bad_input(self):
        for kwargs in (dict(mpg=0), dict(max_range=0), dict(stop_penalty=-1),
                       dict(start_fuel_gallons=51)):
            with self.assertRaises(ValueError):
                plan(100, [C(0, 3)], **kwargs)
