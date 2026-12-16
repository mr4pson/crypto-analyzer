import math
import unittest
from h18 import sim, lots, size, settle, EMPTY, AMOUNTS, SCENARIOS


def bar(code="A"):
    return dict(code=code,op=100,close=102,prior=1,mult=1,out=95,out_mult=1)


class IntegerExecution(unittest.TestCase):
    def test_rounding(self):
        for sign in (-1,1):
            self.assertEqual(lots(sign*.999),0)
            self.assertEqual(lots(sign*1.5,True),sign*2)
            self.assertEqual(lots(sign*1.5,True,1.9),sign)

    def test_split_account(self):
        for eq,wanted in [(300,1),(150,0)]:
            q,_,_ = size({"a":EMPTY},{"a":bar()},True,{"a":.5},eq,eq,.2,.0006,False)
            self.assertEqual(q["a"],wanted)

    def test_reserve_and_frozen_position(self):
        p = dict(a=(5,100,1,"A"),b=EMPTY)
        b = dict(a=dict(mark=100,code="A"),b=bar("B"))
        q,cut,short = size(p,b,True,dict(b=.5),600,600,.6,.0012,False)
        self.assertTrue(cut)
        self.assertFalse(short)
        self.assertNotIn("a",q)
        self.assertEqual(q["b"],2)
        q,_,_ = size(p,b,True,{},300,300,.6,.0012,False)
        self.assertIsNone(q)

    def test_roll(self):
        p = (3,94,1,"B")
        q,_,_ = size({"a":p},{"a":bar()},False,{},1000,1000,.2,.001,False)
        self.assertEqual(q["a"],2)
        pos,pnl,cost = settle(p,bar(),2,.001)
        self.assertAlmostEqual(cost,.485)
        self.assertAlmostEqual(pnl,7-cost)
        self.assertEqual(pos[0],2)

    def test_integer_matches_h17_at_exact_sizes(self):
        for q in (-2,0,3):
            for old in (EMPTY,(1,99,1,"A"),(-1,103,1,"B")):
                self.assertEqual(settle(old,bar(),q,.001),sim.trade(old,bar(),q*100,.001))

    def test_outputs(self):
        data = sim.read(sim.REPORT/"h18-results.json")
        self.assertEqual(len(data),2*len(AMOUNTS)*len(SCENARIOS))
        for row in data:
            a = row["audit"]
            self.assertNotIn("stop",a)
            self.assertLessEqual(a["filled"],a["goals"])
            self.assertAlmostEqual(row["final"],row["capital"]*math.prod(1+x/100 for x in row["annual"].values()),places=5)
            if row["scenario"]=="noInterest":
                self.assertEqual(a["interest"],0)
            if row["portfolio"]=="control":
                self.assertEqual(row["capital"],2*row["futuresCapital"])
                expected = row["futuresCapital"]*(1+sim.read(sim.REPORT/"h17-results.json")["adjusted"]["portfolios"]["cash"]["final"]/sim.CAP)
                self.assertAlmostEqual(row["final"],expected+a["interest"]+sum(x["net"] for x in a["byAsset"].values()),places=5)
