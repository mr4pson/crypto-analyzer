import importlib.util
from pathlib import Path
import unittest

SPEC = importlib.util.spec_from_file_location("h4_okx", Path(__file__).with_name("h4-okx.py"))
H4 = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(H4)


class CarryTest(unittest.TestCase):
    def test_matched_quantity_cancels_spot_move_and_realizes_basis_compression(self):
        result = H4.round_trip(100, 110, 120, 126, 2, 1)
        capital = 100 * 1.0005 * 1.001 + 110
        self.assertAlmostEqual(result["basis"], 4 / capital)
        self.assertAlmostEqual(result["funding"], 2 / capital)
        self.assertAlmostEqual(result["net"],
                               result["basis"] + result["funding"] - result["fees"] - result["slippage"])
        self.assertLess(H4.round_trip(100, 110, 120, 126, 2, 2)["net"], result["net"])

    def test_counts_only_interior_settlements_and_preserves_negative_funding(self):
        day = H4.DAY
        step = H4.MARK_STEP
        prices = {0: [100, 100, 100, 100], day: [100, 100, 100, 100]}
        marks = {ts: [100, 100, 100, 100] for ts in range(0, day, step)}
        rates = {0: 0.1, 2 * step: 0.001, 4 * step: -0.002, day: 0.1}
        result = H4.carry_window(0, day, prices, prices, marks, rates)
        self.assertEqual(result["settlements"], 2)
        self.assertLess(result["normal"]["funding"], 0)
        self.assertEqual(H4.carry_window(0, day, prices, prices, marks, {2 * step: 0.001}),
                         {"unavailable": "funding gap"})

    def test_rally_can_exhaust_short_collateral_even_if_final_spread_is_flat(self):
        day = H4.DAY
        step = H4.MARK_STEP
        prices = {0: [100, 100, 100, 100], day: [100, 100, 100, 100]}
        marks = {ts: [100, 100, 100, 100] for ts in range(0, day, step)}
        marks[step][1] = 210
        result = H4.carry_window(0, day, prices, prices, marks, {2 * step: 0.01, 4 * step: 0.01})
        self.assertGreater(result["normal"]["net"], 0)
        self.assertLess(result["normal"]["minMarginBuffer"], 0)
        self.assertIsNone(H4.summarize([result], "normal")["compound"])

    def test_realized_takes_priority_and_a_null_rate_is_not_imputed(self):
        archive = {str(H4.HOUR): 0.05, str(2 * H4.HOUR): 0.07}
        recent = {str(H4.HOUR): [0.01, 0.05], str(2 * H4.HOUR): [None, 0.07]}
        merged, audit = H4.funding_data(archive, recent, H4.DAY)
        self.assertEqual(merged, {H4.HOUR: 0.01})
        self.assertEqual(audit["differentFromRealized"], 1)
        self.assertEqual(len(audit["restNullActual"]), 1)

    def test_tolerates_only_small_settlement_delays_and_works_without_recent_rest(self):
        gap = H4.STANDARD_FUNDING
        merged, audit = H4.funding_data({str(gap + 2_000): 0.01, str(2 * gap + 61_000): 0.02}, {}, H4.DAY)
        self.assertEqual(merged, {gap: 0.01, 2 * gap + 61_000: 0.02})
        self.assertEqual(audit["alignedWithin3Seconds"], 1)
        self.assertIsNone(audit["restFirst"])


if __name__ == "__main__":
    unittest.main()
