import unittest
from h15 import align


class PortfolioTests(unittest.TestCase):
    def test_calendar_and_inherited_positions(self):
        a = dict(dates=["1","2","3","4"],dailyReturns=[.5,.1,.1,.2])
        b = dict(dates=["2","4"],dailyReturns=[-.1,-.2])
        c = dict(dates=["1","2","4"],dailyReturns=[0,0,.03])
        dates, nav = align(dict(H13b=a,H14=b,cash=c))
        self.assertEqual(dates, ["2","4"])
        self.assertAlmostEqual(nav["mix"][-1], (1.32+.8)/2)
        self.assertAlmostEqual(nav["control"][-1], (1.32+1.03)/2)

    def test_no_rebalancing_or_extra_cash(self):
        a = dict(dates=["1","2","3"],dailyReturns=[0,1,-.5])
        b = dict(dates=a["dates"],dailyReturns=[0,0,0])
        c = dict(dates=a["dates"],dailyReturns=[0,.1,.1])
        _, nav = align(dict(H13b=a,H14=b,cash=c))
        self.assertEqual(nav["mix"],[1,1.5,1])
        self.assertAlmostEqual(nav["control"][-1],1.105)

    def test_duplicate_close(self):
        a = dict(dates=["1","1"],dailyReturns=[0,0])
        with self.assertRaises(AssertionError):
            align(dict(H13b=a,H14=a,cash=a))
