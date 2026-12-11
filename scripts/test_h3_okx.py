import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("h3_okx", Path(__file__).with_name("h3-okx.py"))
h3 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h3)


class ExecutionTest(unittest.TestCase):
    def test_absolute_l2_updates_and_taker_sweep(self):
        levels = {100: 2, 101: 4}
        h3.apply_levels(levels, [["100", "0", "0"], ["101", "2", "1"], ["102", "1", "1"]])
        self.assertEqual(levels, {101: 2, 102: 1})
        self.assertEqual(h3.sweep(sorted(levels.items()), 3), (304, 0))
        self.assertEqual(h3.sweep(sorted(levels.items()), 4), (304, 1))

    def test_passive_queue_bypassed_by_trade_through_but_volume_still_capped(self):
        trades = [(2, 1, 1, 100, 100), (3, 2, -1, 101, 100),
                  (4, 3, -1, 100, 1), (5, 4, -1, 99, 0.5)]
        self.assertEqual(h3.passive_fill(trades, 1, 100, 2, 3), (0.5, 5))

    def test_partial_fill_then_taker_completion_excludes_boundary_trades(self):
        case = (101, 10, 100, 1)
        t = 1000
        arrival, denied, cancel, fallback = h3.timing(t, 10, 100)
        market = ([(100, 1)], [(102, 5)])
        books = {point: market for point in (t, arrival, denied, fallback)}
        trades = [(arrival, 1, -1, 100, 10), (arrival + 1, 2, -1, 100, 1.5),
                  (cancel, 3, -1, 100, 10)]
        result = h3.replay(t, 1, case, books, trades, [r[0] for r in trades], [], [])
        self.assertEqual(result["passive"], 0.5)
        self.assertEqual(result["completedMs"], 140)
        self.assertAlmostEqual(result["makerBps"], (101 - 101 + .04 + .051) * 10_000 / 101)
        self.assertAlmostEqual(result["takerBps"], (102 - 101 + .102) * 10_000 / 101)

    def test_post_only_price_is_locked_and_rejection_has_round_trip_latency(self):
        case, t = (101, 10, 100, 1), 1000
        arrival, denied, _, fallback = h3.timing(t, 10, 100)
        books = {t: ([(100, 1)], [(102, 2)]), arrival: ([(98, 2)], [(99, 2)]),
                 denied: ([(100, 2)], [(101, 2)]), fallback: ([(100, 2)], [(102, 2)])}
        result = h3.replay(t, 1, case, books, [], [], [], [])
        self.assertTrue(result["rejected"])
        self.assertEqual(result["passive"], 0)
        self.assertEqual(result["completedMs"], 30)
        self.assertAlmostEqual(result["makerBps"], 10.0)
        self.assertEqual(h3.replay(t, 1, case, books, [], [], [(1005, 1020)], [1020]),
                         {"invalid": "L2 update gap"})


if __name__ == "__main__":
    unittest.main()
