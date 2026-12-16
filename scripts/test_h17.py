import csv
import math
import unittest
from h17 import CAP, REPORT, read, trade, draw


class Tests(unittest.TestCase):
    def test_sizing_precedes_close(self):
        for m in (1,5):
            pos,pnl,cost = trade((0.,0.,0.,None),dict(op=10,close=11,mult=m,prior=2,code="A"),100,.01)
            self.assertEqual(pos[0],5)
            self.assertEqual(cost,1)
            self.assertEqual(pnl,5*m-1)

    def test_roll_has_two_costs_no_price_jump(self):
        pos,pnl,cost = trade((2,100,1,"A"),dict(op=200,close=201,mult=1,prior=1,code="B",
                                                out=100,out_mult=1),None,.01)
        self.assertEqual(pos[0],1)
        self.assertEqual(cost,4)
        self.assertEqual(pnl,-3)

    def test_freeze_and_gap(self):
        frozen,pnl,fee = trade((-2,100,1,"A"),dict(mark=95,code="A"),0,.01)
        self.assertEqual((pnl,fee),(10,0))
        _,pnl2,fee = trade(frozen,dict(op=110,close=112,mult=1,prior=1,code="A"),None,.01)
        self.assertEqual((pnl+pnl2,fee),(-24,0))

    def test_expiry(self):
        pos,pnl,fee = trade((2,90,1,"S"),dict(exit=100,mult=1,prior=1,code="S"),None,.01)
        self.assertEqual((pos[0],pnl,fee),(0,18,2))

    def test_draw(self):
        v = draw([110,88,102,110],["a","b","c","d"],100)
        self.assertEqual(v,dict(dd=20,peak="a",trough="b",recovered="d"))

    def test_no_reset(self):
        stats = read(REPORT/"h17-results.json")["adjusted"]["portfolios"]
        with (REPORT/"h17-daily.csv").open() as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(sorted(set(r["date"] for r in rows)),[r["date"] for r in rows])
        for r in rows:
            for k,other in [("control","cash"),("mix","H14")]:
                self.assertAlmostEqual(float(r[k]),(float(r["H13b"])+float(r[other]))/2,delta=.00011)
        for k,v in stats.items():
            total = CAP*math.prod(1+x["total"]/100 for x in v["years"].values())
            self.assertAlmostEqual(total,float(rows[-1][k]),delta=35)
            self.assertAlmostEqual(v["final"],float(rows[-1][k]),delta=.0001)

    def test_suspension(self):
        x = read(REPORT/"h17-results.json")["adjusted"]["futures"]["events"]
        q = x["2022-02-28"]["priorQty"]
        self.assertNotEqual(q,0)
        for d,e in x.items():
            if "2022-02-28"<=d<="2022-03-23":
                self.assertEqual(e["qty"],q)
                self.assertEqual(e["price"],237025)
        self.assertAlmostEqual(x["2022-03-24"]["pnl"],q*(247750-237025))
