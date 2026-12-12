from unittest import TestCase

from h12 import CARRY, candidates, funding_gaps, settle, summarize
from h12_data import HOUR, candidates as cohort, key, stamp
from h12_gaps import BEGIN, recover


class HedgeTest(TestCase):
    def setUp(self):
        self.data = {k: {i: (100, 100, 100, 50000) for i in range(-24, 400)}
                     for k in ("spot", "perp", "mark")}
        self.data["funding"] = {h: (8, .0005) for h in range(-24, 401, 8)}

    def test_signal_observed_before_entry(self):
        self.data["funding"][-24] = (8, -1)
        del self.data["spot"][1]
        self.assertEqual(next(candidates(self.data, set(), 400))[0], 0)
        self.assertIn("incomplete", settle(self.data, set(), 0))
        self.data["spot"][-1] = (100, 100, 100, 0)
        del self.data["perp"][-2]
        self.assertEqual(next(candidates(self.data, set(), 400))[0], 48)

    def test_cooldown_and_horizon(self):
        self.assertEqual([t for t, _ in candidates(self.data, set(), 400)], [0, 168])
        self.assertEqual(list(candidates(self.data, set(), 169)), [])
        self.assertEqual(next(candidates(self.data, set(), 170))[0], 0)
        self.assertFalse(list(candidates(self.data, {-2}, 170)))

    def test_rates_change_and_missing(self):
        rates = {0: (8, 0), 8: (8, 0), 12: (4, 0), 16: (4, 0)}
        self.assertFalse(funding_gaps(rates, 19))
        self.assertEqual(funding_gaps(rates, 21), {20, 21})
        del rates[8]
        self.assertIn(8, funding_gaps(rates, 19))

    def test_long_spot_short_perp_and_funding_boundaries(self):
        self.data["funding"] = {1: (1, .9), 169: (1, .001)}
        self.data["perp"][169] = (99, 2000, 99, 5)
        self.data["mark"][168] = (100, 110, 110, 0)
        d = settle(self.data, set(), 0)
        self.assertEqual(d["payments"], 1)
        self.assertAlmostEqual(d["funding"], 110*.001*10/3)
        self.assertAlmostEqual(d["basis"], 10/3)
        costs = (200*.002+199*.0016)*10/3
        self.assertAlmostEqual(d["doubled"], (1.11*10/3-2*costs-CARRY)/1000)
        self.assertGreater(d["stress"], 0)

    def test_high_can_exhaust_isolated_reserve(self):
        self.data["mark"][2] = (100, 310, 100, 0)
        self.assertLess(settle(self.data, set(), 0)["normal"], 0)
        self.assertIn("incomplete", settle(self.data, {100}, 0))

    def test_hour_repair_requires_neighbors(self):
        stream = [[i, "2", "3", 0, 0, BEGIN+offset] for i, offset in enumerate([-1, 0, 1, HOUR])]
        self.assertEqual(recover(stream), [2, 2, 2, 12])
        self.assertIsNone(recover(stream[1:]))
        self.assertIsNone(recover(stream[:-1]))
        self.assertIsNone(recover([stream[0], *stream[2:]]))

    def test_cohort_and_time_units(self):
        names = ["BTCUSDT", "ETHUSDT", "1000ABCUSDT", "ABCUSDT", "USDCUSDT", "ABCUSDT_2401"]
        self.assertEqual(cohort([key(s, "funding", "2023-12") for s in names]), ["ABCUSDT"])
        self.assertEqual(stamp(1735689600000000), stamp(1735689600000))

    def test_no_finished_trades(self):
        self.assertFalse(summarize({}, [{"incomplete": "gap"}])["advance"])
