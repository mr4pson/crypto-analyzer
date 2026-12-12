import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from h8_transfer_minutes import analyze
from h8_transfer import START, WINDOW, DAY, STEP, uniform, regime, flows
from h8 import replay


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.trade = (START, START+STEP, START+STEP*2, "A", "B", 1, 1)
        self.data = {a: dict(perp={START+STEP: [100], START+2*STEP: [100]},
                             mark={START+STEP: [100]*4}, rates={START+2*STEP: .001}) for a in ("A", "B")}

    def test_uniform_placement(self):
        for seed in range(1, 201):
            rows = uniform([self.trade]*3, seed)
            self.assertEqual(len(rows), 3)
            self.assertLessEqual(START, rows[0][1])
            self.assertLessEqual(rows[-1][2], START+WINDOW)
            self.assertTrue(all(a[2] <= b[1] for a, b in zip(rows, rows[1:])))
            self.assertTrue(all(r[2]-r[1] == STEP for r in rows))

    def test_regime_past_only(self):
        for price, label in [(105, "up"), (104, "flat"), (95, "down")]:
            tape = {"A": {"spot": {START: [1]*4, START-STEP: [price]*4, START-STEP-30*DAY: [100]*4}}}
            self.assertEqual(regime(tape, START), label)

    def test_lag_and_funding(self):
        self.data["A"]["rates"][START+2*STEP] = .002
        prices = {f"{a}/{t}": {"opens": [100, 110 if a == "A" and t == START+STEP*2 else 100]}
                  for a in self.data for t in self.trade[1:3]}
        total, deals = flows(self.data, [self.trade], 10, prices, 1)
        self.assertAlmostEqual(deals[0]["funding"], -.25)
        self.assertAlmostEqual(total, (25-.25-1.025)/1000)

    def test_transfer_equity_dates(self):
        r = replay(self.data, [self.trade], 2, START, START+2*DAY)
        self.assertAlmostEqual(r["daily"][0], -.002)
        self.assertEqual(r["daily"][1], 0)
        self.assertAlmostEqual(r["total"], flows(self.data, [self.trade], 20)[0])

    def test_minute_replay_and_cache(self):
        report = dict(sha256={}, trades=[self.trade], normal={}, stress={})
        with TemporaryDirectory() as folder, patch("h8_transfer_minutes.load", return_value=(self.data, {}, {})), \
                patch("h8_transfer_minutes.collect", return_value=("", {"opens": [100]*6})) as fetch:
            analyze(None, report, Path(folder))
            analyze(None, report, Path(folder))
            self.assertEqual(fetch.call_count, 4)
            self.assertEqual(report["minuteWindows"], 4)
            for lag in ("1", "5"):
                self.assertAlmostEqual(report["normal"]["delayed"][lag], -.001)
                self.assertAlmostEqual(report["stress"]["delayed"][lag], -.002)
            self.data["A"]["perp"][START+STEP][0] = 99
            with self.assertRaisesRegex(ValueError, "minute mismatch"):
                analyze(None, report, Path(folder))
