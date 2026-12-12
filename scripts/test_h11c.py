from decimal import Decimal
import unittest

from h11c import ETH, build, diagnostics, validate


def trades(*entries):
    yield ["timestamp", "price", "symbol", "trdMatchID", "size"]
    for i, (t, p) in enumerate(entries):
        yield [str(t), str(p), ETH, str(i), "0.1"]


class ReconstructionTest(unittest.TestCase):
    def test_boundary_ties_and_decimal_volume(self):
        entries = [(0, 4), (0, 7), ("299.9999", 3), (300, 9), ("86399.9", 2)]
        bars, stats = build(trades(*entries), 0)
        self.assertEqual(bars[0], (4, 7, 3, 3, Decimal("0.3")))
        self.assertEqual(bars[1][0], 9)
        self.assertEqual(bars[-1][3], 2)
        self.assertEqual(stats["empty"], 285)
        self.assertEqual(Decimal(stats["maxGapSeconds"]), Decimal("86099.9"))
        reverse, info = build(trades(*reversed(entries)), 0)
        self.assertEqual(bars, reverse)
        self.assertTrue(info["reverse"])

    def test_bad_rows(self):
        for field, value in [(0, "86400"), (0, "-0.01"), (1, "NaN"), (1, "0"), (2, "BTCUSDT"),
                             (3, "0"), (3, " "), (4, "Infinity"), (4, "-1")]:
            rows = list(trades((1, 1), (2, 3)))
            rows[-1][field] = value
            with self.assertRaises(ValueError):
                build(iter(rows), 0)

    def test_order_and_day_edges(self):
        with self.assertRaisesRegex(ValueError, "Mixed"):
            build(trades((1, 1), (3, 1), (2, 1)), 0)
        _, info = build(trades((1001, 2), (1010, 3)), 1000)
        self.assertEqual(info["maxGapSeconds"], "86390")

    def test_exact_overlap_and_protected_source(self):
        bar = (1, 2, 1, 2, 5)
        source = [None, bar, bar]
        self.assertTrue(validate([bar, bar], source, 1)["accepted"])
        self.assertFalse(validate([None, bar], source, 1)["accepted"])
        self.assertFalse(validate([bar, None], source, 1)["accepted"])
        self.assertFalse(validate([bar, bar], [None, None], 1)["accepted"])
        report = validate([bar, (1, 2, 1, 2, Decimal("5.00001"))], source, 1)
        self.assertFalse(report["accepted"])
        self.assertEqual(report["mismatches"]["volume"], 1)
        with self.assertRaises(ValueError):
            validate([bar, bar], [bar, bar], 1)

    def test_diagnostics_never_use_pre_overlap_history(self):
        history = [(100, 100, 100, 100, 1)]*(168*12)
        sale = [(100, 100, 99, 99, 2)]*12
        same_close = [(99, 100, 99, 99, 2)]*12
        result = diagnostics(history+sale, history+same_close)
        self.assertEqual(result["hoursAfterWarmup"], 1)
        self.assertEqual(result["onlyOpenDiffers"], 12)
        self.assertEqual(result["tradesOnlySales"], 1)
        self.assertEqual(result["apiOnlySales"], 0)
        self.assertIsNone(diagnostics([None], [sale[0]]))
