import unittest
from h10 import decision, execute, pnl


class H10Tests(unittest.TestCase):
    def setUp(self):
        self.book = {"asks": [[101, .25], [103, 2]], "bids": [[99, .1], [98, 2]]}

    def test_partial_levels(self):
        self.assertEqual(execute(self.book, "asks", 1), (102.5, 2))
        self.assertAlmostEqual(execute(self.book, "bids", 1)[0], 98.1)

    def test_incomplete_or_crossed(self):
        with self.assertRaises(ValueError):
            execute(self.book, "bids", 3)
        self.book["asks"][0][0] = 98
        with self.assertRaises(ValueError):
            execute(self.book, "asks", 1)

    def test_linear_hedge(self):
        for spot in [50, 100, 150]:
            result = pnl([100, 104, spot, spot+1], 2, 180, 0)
            self.assertAlmostEqual(result["pnlBeforeCapital"], 3/308)
            self.assertAlmostEqual(result["capital"], 616)

    def test_expenses(self):
        result = pnl([100]*4, 1, 100, 1)
        self.assertAlmostEqual(result["costs"], .38)
        self.assertAlmostEqual(result["net"], -.38/300.19-.03*20/365)
        self.assertAlmostEqual(pnl([100]*4, 1, 100, 2)["costs"], .76)

    def test_margin(self):
        self.assertLess(pnl([100]*4, 1, 300, 1)["minBufferFraction"], 0)

    def test_gate(self):
        def case(rate, buffer=1):
            return dict(entryPremium=.01, normal=dict(net=rate),
                        stress=dict(net=rate, minBufferFraction=buffer, zeroExitBasisGross=.01))
        self.assertTrue(decision([case(.1), case(.1), case(-.1)])["simulate"])
        self.assertFalse(decision([case(.1), case(.1), case(-.1, -1)])["simulate"])
        self.assertFalse(decision([case(.5), case(0), case(0)])["simulate"])
        with self.assertRaises(ValueError):
            decision([case(.1)])
