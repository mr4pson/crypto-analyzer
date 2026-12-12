import unittest
from h7 import DAY, STEP, SLOT, VENUES, validate, select, quarter, summarize


class FundingScreen(unittest.TestCase):
    def setUp(self):
        self.bars = {t: [100]*4 for t in range(-STEP, DAY, STEP)}
        self.rates = {t: 0 for t in range(-90*DAY+SLOT, DAY, SLOT)}
        self.data = {v: (self.bars.copy(), self.rates.copy()) for v in VENUES}
        self.data["OKX"][1][0] = .01

    def test_clock(self):
        bars = {t: self.bars[t] for t in [0, STEP, SLOT]}
        validate(bars, {0: 0, SLOT+29: .01}, 0, SLOT)
        for rates in ({0: 0}, {0: 0, SLOT: 0, SLOT+1: .01}, {0: 0, SLOT+60001: .01}):
            with self.assertRaises(ValueError):
                validate(bars, rates, 0, SLOT)

    def test_no_future_rate(self):
        self.data["Binance"][1][SLOT] = 10
        self.assertEqual(select(self.data, STEP, VENUES), ("Binance", "OKX"))

    def test_funding_and_four_executions(self):
        self.data["OKX"][1][SLOT] = .003
        self.data["Binance"][1][SLOT] = .001
        row = quarter(self.data, STEP, 3*STEP, VENUES, .002)
        self.assertAlmostEqual(row["funding"], .0005)
        self.assertAlmostEqual(row["execution"], .002)
        self.assertAlmostEqual(row["net"], -.0015-.03/3/365)

    def test_equal_quantity_and_spread(self):
        self.data["OKX"][0][0] = [125]*4
        self.data["OKX"][0][STEP] = [130]*4
        self.data["Binance"][0][STEP] = [110]*4
        row = quarter(self.data, STEP, SLOT, VENUES, 0)
        self.assertAlmostEqual(row["spread"], .01)

    def test_margin_is_per_venue(self):
        self.data["OKX"][0][STEP] = [100, 310, 100, 100]
        row = quarter(self.data, STEP, SLOT, VENUES, 0)
        self.assertLess(row["reserve"], 0)
        self.assertFalse(summarize([dict(row, net=.1)]*14)["simulate"])
