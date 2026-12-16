import csv
import unittest
from h19 import charge, threshold, after_tax, sim


class AuditTests(unittest.TestCase):
    def test_tax(self):
        self.assertEqual(charge(-100),0)
        self.assertEqual(charge(2400000),312000)
        self.assertEqual(charge(2500000),327000)
        self.assertAlmostEqual(after_tax(100,dict(a=10,b=-10)),97.83)

    def test_threshold(self):
        self.assertEqual(threshold([1,-1,0,1,1]),15)
        self.assertIsNone(threshold([1,0]))
        self.assertEqual(threshold([1,1]),0)

    def test_grid(self):
        with (sim.REPORT/"h19-grid.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows),588)
        summary = sim.read(sim.REPORT/"h19-results.json")["summary"]
        self.assertEqual(len(summary),28)
        for group in summary:
            points = [x for x in rows if all(x[k]==str(group[k]) for k in ("capital","scenario","portfolio"))]
            self.assertEqual([int(x["rateSharePct"]) for x in points],list(range(0,101,5)))
            failed = [int(x["rateSharePct"]) for x in points if float(x["premiumPP"])<=0]
            cut = max(failed,default=-5)+5
            self.assertEqual(group["threshold"],cut if cut<=100 else None)
            self.assertAlmostEqual(float(points[17]["premiumPP"]),group["premium85"])
