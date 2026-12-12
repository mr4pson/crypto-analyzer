import unittest
from h6 import ASSETS, DAY, STEP, START, JAN, END, replay, selection


class H6Test(unittest.TestCase):
    def setUp(self):
        self.data = {a: {"swap": {t: [1, 1, 1, 1] for t in range(JAN, END+1, STEP)},
                         "rates": {}, "initial": 0, "late": set()} for a in ASSETS}

    def test_no_lookahead(self):
        a = ASSETS[0]
        self.data[a]["swap"][START-STEP][3] = 2
        self.data[a]["swap"][START][3] = .1
        picks = selection(self.data, START, 20, 2, None)
        self.assertEqual(picks[a], 1)
        self.assertEqual(sum(picks.values()), 0)

    def test_gross_and_weekly_costs(self):
        result = replay(self.data, .003)
        self.assertEqual(result["legs"], 128)
        self.assertAlmostEqual(result["total"], .997**32-1)
        self.assertAlmostEqual(result["net"], -result["costs"])

    def test_boundary_funding_once_and_direction(self):
        for a, sign in [(ASSETS[0], 1), (ASSETS[-1], -1)]:
            t = START+7*DAY
            self.data[a]["rates"][t] = .01
            self.assertAlmostEqual(replay(self.data, 0)["net"], sign*1.25)
            self.data[a]["rates"].clear()

    def test_late_terminal_rate(self):
        item = self.data[ASSETS[0]]
        item["rates"][END] = .01
        item["late"].add(END)
        self.assertAlmostEqual(replay(self.data, 0)["net"], 1.25)
        self.assertEqual(replay(self.data, 0, actual=True)["net"], 0)

    def test_intraday_short_risk(self):
        self.data[ASSETS[0]]["swap"][START][1] = 10
        self.assertLess(replay(self.data, 0)["buffer"], 0)
