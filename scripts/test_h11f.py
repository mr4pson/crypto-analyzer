import unittest
from collections import Counter

import numpy as np
import pandas as pd

from h11f import (MAIN, SPLIT, N, Rule, bootstrap, features, match, passive,
                  replay, schedule, shuffled, times)


class SelloffTest(unittest.TestCase):
    def test_known_at_close_and_past_volume(self):
        df = pd.DataFrame(dict(open=100., close=100., volume=1., oiAtStart=100.), index=range(171*12))
        df.loc[168*12:169*12-1, "volume"] = 2
        df.loc[169*12-1, "close"] = 99
        df.loc[169*12, "oiAtStart"] = 98
        df.loc[169*12:, "open"] = 200
        self.assertEqual(schedule({"A": features(df)}, MAIN), [(168, "A")])
        self.assertEqual(times(168, MAIN), (169*12+2, 173*12+2))
        self.assertEqual(schedule({"A": features(df)}, Rule(oi=2.5)), [])

    def test_matching_prioritizes_count_and_enforces_market_year(self):
        f = pd.DataFrame(dict(drop=[1.5, 1., 1.4, 2., 1.], volume=[2]*5),
                         index=[1, 2, 3, 4, SPLIT])
        events = [(1, "A"), (2, "A"), (SPLIT, "A")]
        controls = [(3, "A"), (4, "A"), (3, "B")]
        self.assertEqual(match({"A": f}, events, controls), [(0, 1), (1, 0)])

    def test_midnight_funding_and_execution_costs(self):
        opens = np.full(600, 100.)
        closes = opens.copy()
        # Signal at 21:00, entry 22:10, exit 02:10.
        start, end = times(21, MAIN)
        opens[end] = 110
        closes[287] = 102
        paid = np.zeros(600)
        paid[[start, 288, end, end+1]] = [7, .2, -.1, 20]
        tapes = {"A": (opens, closes, paid.cumsum())}
        nav, deals = replay(tapes, [(21, "A")], 10)
        self.assertAlmostEqual(nav[0], 1000+5*(2-.1-.2))
        self.assertAlmostEqual(deals[0]["funding"], -.5)
        self.assertAlmostEqual(nav[-1], 1000+50-.5-1.05)
        with self.assertRaises(ValueError):
            replay(tapes, [(21, "A"), (22, "A")], 10)

    def test_size_compounds(self):
        opens = np.full(1000, 100.)
        for t in (1, 25):
            opens[times(t, MAIN)[1]] = 120
        nav, _ = replay({"A": (opens, opens, np.zeros(1000))}, [(1, "A"), (25, "A")], 0)
        self.assertAlmostEqual(nav[-1], 1210)

    def test_basket_and_cash_reserve(self):
        o, c, paid = np.full(N, 100.), np.full(N, 110.), np.zeros(N)
        paid[288:] = 1.
        nav = passive(dict.fromkeys(["A", "B"], (o, c, paid)), 10)
        self.assertAlmostEqual(nav[0], 1000+50-5-.5)
        self.assertAlmostEqual(nav[-1], 1000+50-5-.5-.55)

    def test_random_exposure(self):
        rows = [(t*24+168, "A" if t%3 else "B") for t in range(0, 700, 5)]
        mix = lambda r: Counter((s, h < SPLIT) for h, s in r)
        for seed in range(1, 201):
            sample = shuffled(rows, seed)
            self.assertEqual(mix(rows), mix(sample))
            self.assertTrue(all(y[0]-x[0] >= 24 for x, y in zip(sample, sample[1:])))
            self.assertLess(times(sample[-1][0], MAIN)[1], N)
        self.assertEqual(shuffled(rows, 1), shuffled(rows, 1))

    def test_week_blocks(self):
        self.assertEqual(bootstrap([1, -1, 2, -2], [0, 0, 1, 1], 1107), [0, 0, 0])
