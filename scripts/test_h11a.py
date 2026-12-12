import unittest
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from h11_data import DAYS, key
from h11a import WARM, aggregate, classify, counts, coverage, passes_coverage, read_day
from h11a_fetch import cache
from h11a_gaps import check

BTC, ETH = "BTCUSDT", "ETHUSDT"


class CapacityTest(unittest.TestCase):
    def test_trade_gap_and_boundary(self):
        trades = [[1, 0, 0, 8, 10, 299999], [2, 0, 0, 11, 14, 900000],
                  [4, 0, 0, 17, 18, 1200001]]
        result = check(trades, [300000, 600000, 1200000])
        self.assertFalse(result["600000"]["inside"])
        self.assertEqual(result["300000"]["idGap"], 0)
        self.assertTrue(result["1200000"]["inside"])
        self.assertEqual(result["1200000"]["idGap"], 2)
        self.assertEqual(result["1200000"]["aggregateGap"], 1)
        with self.assertRaisesRegex(ValueError, "Missing next"):
            check(trades, [1800000])

    def setUp(self):
        self.hours = [(100, 100, 10)]*(WARM+3)
        self.hours[WARM] = (100, 99, 20)
        self.oi = [100]*(len(self.hours)*12)
        self.oi[(WARM+1)*12] = 98

    def test_inclusive_thresholds_and_no_future(self):
        self.hours[-1] = None
        self.oi[(WARM+1)*12+1] = None
        self.assertEqual(classify(self.hours, self.oi, WARM), (True, "event"))
        self.hours[WARM] = (100, 99, Decimal("19.999"))
        self.assertEqual(classify(self.hours, self.oi, WARM), (False, "other"))
        self.hours[WARM] = (100, Decimal("99.001"), 20)
        self.assertEqual(classify(self.hours, self.oi, WARM), (False, "other"))

    def test_control_and_intermediate(self):
        for end, label in [(99, "other"), (100, "control"), (101, "control")]:
            self.oi[(WARM+1)*12] = end
            self.assertEqual(classify(self.hours, self.oi, WARM), (True, label))

    def test_coverage_gates(self):
        sale = dict(hours=100, missing=5)
        ordinary = dict(hours=9800, missing=196)
        self.assertTrue(passes_coverage(9900, 10000, sale, ordinary))
        self.assertFalse(passes_coverage(9900, 10001, sale, ordinary))
        self.assertFalse(passes_coverage(9900, 10000, sale, dict(ordinary, missing=195)))
        self.assertFalse(passes_coverage(9900, 10000, dict(sale, missing=6), dict(ordinary, missing=600)))
        self.assertFalse(passes_coverage(9800, 9800, dict(hours=0, missing=0), ordinary))

    def test_minimum_activity_each_year(self):
        records = [(24*i, BTC) for i in range(0, 365*4, 14)]
        self.assertTrue(counts(records)["eligible"])
        self.assertFalse(counts(records[:99])["eligible"])
        self.assertFalse(counts([(24*i, BTC) for i in range(100)])["eligible"])

    def test_missing_oi_stays_in_denominator(self):
        for j in range(13):
            oi = self.oi.copy()
            oi[WARM*12+j] = None
            report, records = coverage(self.hours, oi, BTC)
            self.assertEqual(report["selloff"], dict(hours=1, missing=1))
            self.assertFalse(report["eligible"])
            self.assertFalse(records["event"])

    def test_midnight_and_excluded_last_hour(self):
        self.hours[-1] = (100, 99, 22)
        self.oi[WARM*12] = None
        report, _ = coverage(self.hours, self.oi, BTC)
        self.assertEqual(report["usable"], 2)
        self.assertEqual(report["selloff"]["hours"], 1)
        self.assertEqual(report["ordinary"]["hours"], 1)

    def test_history_and_missing_bars(self):
        self.assertIsNone(classify(self.hours, self.oi, WARM-1))
        self.hours[0] = None
        self.assertIsNone(classify(self.hours, self.oi, WARM))
        self.assertIsNotNone(classify(self.hours, self.oi, WARM+1))
        rows = [["t", "1", "2", "1", "2", "0.1"]]*12
        self.assertEqual(aggregate(rows), (1, 2, Decimal("1.2")))
        rows[5] = None
        self.assertIsNone(aggregate(rows))

    def test_cooldown_across_years_and_markets(self):
        t = 365*24-1
        result = counts([(t, ETH), (t, BTC), (t+23, BTC), (t+24, ETH)])
        self.assertEqual(result["bySymbol"], {BTC: 1, ETH: 1})
        self.assertEqual(result["years"]["2024"], dict(raw=2, kept=1))
        self.assertEqual(result["raw"], 4)
        self.assertFalse(result["eligible"])

    def test_cached_checksum_is_rechecked_offline(self):
        name = key(BTC, "metrics", DAYS[0])
        digest = sha256(b"test").hexdigest().encode()
        with TemporaryDirectory() as folder, patch("h11a_fetch.download", side_effect=[digest, b"test"]):
            root = Path(folder)
            cache(root, name)
            cache(root, name)
            (root/Path(name).name).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "Checksum"):
                read_day(root, BTC, "metrics", DAYS[0], sha256())
