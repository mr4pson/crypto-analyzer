import unittest
from h13h import Reserve, F, h


class ReserveTests(unittest.TestCase):
    def test_fixed(self):
        r = Reserve('50',0,{'a':10,'b':15})
        c = r.begin(0,'a',1000,1000,0,{})
        self.assertEqual(r.qty,49)
        self.assertEqual(c,r.begin(1,'b',c,1100,0,{}))
        self.assertAlmostEqual(r.finish(c,15,True),49*15*(1-F))

    def test_settlement(self):
        r = Reserve('dyn',0,{'a':10,'b':10,'c':10})
        c = r.begin(0,'a',1000,1000,0,{})
        r.finish(c,10,False)
        self.assertEqual(r.qty,79)
        self.assertEqual(c,r.begin(1,'b',c,999,2000,{}))
        self.assertGreater(r.pending,0)
        self.assertEqual(r.begin(2,'holiday',c,999,0,None),c)
        due = r.pending
        self.assertAlmostEqual(r.begin(3,'c',c,999,0,None),c+due)
        self.assertEqual(r.pending,0)

    def test_fifo(self):
        r = Reserve('dyn',.13,{})
        r.qty = 3
        r.lots.extend([[1,10],[2,11]])
        r.sell(2,12)
        self.assertAlmostEqual(r.levy,.13*(24*(1-F)-21))
        self.assertEqual(list(r.lots),[[1,11]])

    def test_results(self):
        with (h.OUT/'h13h.csv').open() as f:
            rows = list(h.csv.DictReader(f))
        self.assertEqual(len(rows),96)
        for r in rows:
            gaps = [int(r[f'days{x}']) for x in (20,30,35,40)]
            self.assertEqual(gaps,sorted(gaps))
            if r['mode']=='0':
                self.assertEqual(float(r['fundFees']),0)


if __name__=='__main__':
    unittest.main()
