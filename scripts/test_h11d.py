from datetime import date, timedelta
import unittest

from h11c import build
from h11d import LENGTH, catalog, estimate, full_hours, summary
from h11d_fetch import START_MS, END_MS, FIRST, STEP, QUARTERS, chunks


class CapacityAuditTest(unittest.TestCase):
    def test_quarters_include_leap_day(self):
        self.assertEqual(list(QUARTERS.values()), [90, 91, 92, 92, 91, 91, 92, 92])
        self.assertEqual(sum(QUARTERS.values()), LENGTH)
        cursor = START_MS
        for start, n in chunks():
            self.assertEqual(start, cursor)
            self.assertTrue(0 < n <= 200)
            cursor += n*STEP
        self.assertEqual(cursor, END_MS)

    def test_catalog_missing_and_duplicate(self):
        names = [FIRST+timedelta(days=i) for i in range(LENGTH)]
        names[-1] = FIRST
        raw = "".join(f'<a href="BTCUSDT{day}.csv.gz">BTCUSDT{day}.csv.gz</a>' for day in names)
        days, result = catalog(raw.encode(), "BTCUSDT")
        self.assertEqual(result["missingOrDuplicate"], ["2023-01-01", "2024-12-31"])
        self.assertEqual(len(days), 729)
        with self.assertRaises(ValueError):
            catalog(raw.encode(), "ETHUSDT")

    def test_hour_edges(self):
        valid = [True]*289
        self.assertEqual(len(full_hours(valid[:-1])), 23)
        self.assertEqual(sum(full_hours(valid)), 24)
        valid[12] = False
        self.assertEqual(full_hours(valid), [False, False]+[True]*22)
        hundred = [True]*1201
        hundred[1] = False
        self.assertTrue(summary(hundred)["passed"])
        hundred[13] = False
        self.assertFalse(summary(hundred)["passed"])

    def test_symbol_is_explicit(self):
        rows = [["timestamp", "symbol", "size", "price", "trdMatchID"], ["1", "BTCUSDT", "2", "3", "x"]]
        self.assertEqual(build(iter(rows), 0, "BTCUSDT")[0][0], (3, 3, 3, 3, 2))
        with self.assertRaises(ValueError):
            build(iter(rows), 0)

    def test_costs_preserve_failed_samples(self):
        samples = {day: dict(bytes=10, trades=3) for day in QUARTERS}
        samples[date(2024, 2, 15)]["bytes"] = 20
        cost = estimate(samples)
        self.assertEqual(cost["weightedBytes"], 7310+910)
        self.assertEqual(cost["heavyBytes"], 14620)
        self.assertEqual(cost["weightedTrades"], 2193)
        del samples[date(2024, 2, 15)]["trades"]
        self.assertIsNone(estimate(samples)["weightedTrades"])
