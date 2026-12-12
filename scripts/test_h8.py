import unittest
import numpy as np
from h8 import START, STEP, DAY, WINDOW, eligible, fit, replay, schedule, shuffle


class PairsTest(unittest.TestCase):
    def setUp(self):
        self.data = {a: {key: {t: [1.]*4 for t in range(START, START+WINDOW+STEP, STEP)}
                         for key in ("mark", "perp")} for a in ("A", "B")}
        for item in self.data.values():
            item["rates"] = {}
        self.models = {START: {("A", "B"): dict(a=0, b=1, sigma=.1, p=.01)}}
        self.trade = (START, START+STEP, START+2*STEP, "A", "B", 1, -1)

    def test_closed_history_only(self):
        rng = np.random.default_rng(7)
        for i in range(60*6):
            for a in self.data:
                self.data[a]["perp"][START-60*DAY+i*STEP] = [1, 1, 1, np.exp(.01*i+rng.normal(0, .03))]
        result = fit(self.data, START, 60)
        self.data["A"]["perp"][START][3] = 999
        self.assertEqual(result, fit(self.data, START, 60))
        self.assertEqual(len(eligible(result)), 1)

    def test_next_open_and_zero_exit(self):
        self.data["A"]["perp"][START][3] = 1.3
        self.assertEqual(schedule(self.data, self.models, 2), [self.trade])
        self.models[START]["A", "B"]["p"] = .05
        self.assertEqual(schedule(self.data, self.models, 2), [])

    def test_negative_signal_and_boundary(self):
        for row in self.data["A"]["perp"].values():
            row[3] = .5
        trade, = schedule(self.data, self.models, 2)
        self.assertEqual((trade[1], trade[2], trade[-1]), (START+STEP, START+WINDOW, 1))

    def test_short_funding_and_fees(self):
        self.data["A"]["rates"] = {START+STEP: 1, START+2*STEP: .01}
        r = replay(self.data, [self.trade], 1)
        self.assertAlmostEqual(r["funding"], 2.5)
        self.assertAlmostEqual(r["costs"], 1)
        self.assertAlmostEqual(r["total"], .0015)

    def test_beta_hedge(self):
        self.data["A"]["perp"][START+2*STEP][0] = 1.2
        self.data["B"]["perp"][START+2*STEP][0] = 1.1
        r = replay(self.data, [(*self.trade[:5], 2, -1)], 0)
        self.assertAlmostEqual(r["total"], 0)

    def test_control_preserves_duration(self):
        a, b = shuffle([self.trade, self.trade], 9)
        self.assertTrue(START <= a[1] < a[2] <= b[1] < b[2] <= START+WINDOW)
        self.assertEqual(a[2]-a[1], STEP)
        self.assertEqual(b[2]-b[1], STEP)

    def test_margin_on_intrabar_move(self):
        self.data["A"]["mark"][START+STEP][1] = 6
        self.assertLess(replay(self.data, [self.trade], 1)["reserve"], 0)
