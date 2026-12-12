import unittest
from h9 import ASSETS, BASE, WEEK, HOUR, Bar, Event, events, parse, select, shuffle, simulate


class SellPressure(unittest.TestCase):
    def setUp(self):
        self.flat = Bar(100, 0, 10, .5)
        self.data = {a: [self.flat]*(WEEK+60) for a in ASSETS}
        self.event = Event(2, "ADA", .03, 4, .6, 10)

    def test_taker_quote_and_grid(self):
        row = [0, 100, 101, 99, 100, 1, HOUR-1, 100, 2, 1, 40, 0]
        self.assertAlmostEqual(parse(row, 0).sell, .6)
        with self.assertRaises(ValueError):
            parse(row, HOUR)

    def test_previous_week_and_delay(self):
        self.data["ADA"][WEEK] = Bar(100, -.03, 40, .6)
        self.data["ADA"][WEEK+1] = Bar(1, .8, 5000, .2)
        self.assertEqual(list(events(self.data)), [self.event])

    def test_market_wide_drop(self):
        for rows in self.data.values():
            rows[WEEK] = Bar(100, -.04, 100, .7)
        self.assertEqual(list(events(self.data)), [])

    def test_rank_overlap_and_end(self):
        second = self.event._replace(hour=8)
        candidates = [self.event._replace(asset="BNB"), self.event, self.event._replace(hour=7),
                      self.event._replace(hour=14), second]
        self.assertEqual(select(candidates, BASE, 15), [self.event, second])

    def test_costs_and_others(self):
        self.data["ADA"][WEEK+8] = self.flat._replace(opening=110)
        r = simulate(self.data, [self.event], 6, .003)
        self.assertAlmostEqual(r["total"], .5*(1.1*.997/1.003-1))
        self.assertAlmostEqual(r["costs"], .003*r["turnover"])
        self.assertAlmostEqual(simulate(self.data, [self.event], 6, 0, "others")["total"], 0)

    def test_cross_midnight(self):
        self.data["ADA"][WEEK+24] = self.flat._replace(opening=90)
        r = simulate(self.data, [self.event._replace(hour=22)], 6, 0)
        self.assertAlmostEqual(r["daily"][0], -.05)
        self.assertAlmostEqual(r["daily"][1], 50/950)
        self.assertAlmostEqual(r["total"], 0)

    def test_matched_random(self):
        rows = shuffle([self.event]*5, 6, 2, 35)
        self.assertEqual(len(rows), 5)
        self.assertTrue(2 <= rows[0].hour and rows[-1].hour+6 <= 35)
        self.assertTrue(all(b.hour-a.hour >= 6 for a, b in zip(rows, rows[1:])))
