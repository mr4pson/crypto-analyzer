import unittest
from h25_h26 import REPORT, DATES, ASSETS, economics, window, csv, json, np, H


class CarryTests(unittest.TestCase):
    def test_calendar(self):
        stop = 0
        for d in DATES:
            a,b,_ = window(d)
            self.assertGreater(a,stop)
            self.assertEqual(b-a,80*24*H)
            stop = b

    def test_flat_basis(self):
        x = economics(100,120,101,121,0,1)
        self.assertAlmostEqual(x['netPct'],-100*(.33+.222)/302.15)

    def test_sign(self):
        x = economics(100,70,105,71,-2,0)
        self.assertAlmostEqual(x['netPct'],200/310)

    def test_ledger(self):
        with (REPORT/'h25-h26-windows.csv').open() as f:
            data = list(csv.DictReader(f))
        self.assertEqual(len(data),176)
        report = json.loads((REPORT/'h25-h26-results.json').read_bytes())
        for mode in ('H25','H26'):
            for k in (1,2):
                out = {}
                for r in data:
                    if r['mode']!=mode or int(r['mult'])!=k:
                        continue
                    self.assertEqual(int(r['events']),240 if mode=='H25' else 0)
                    a,b,u,v,flow = [float(r[key]) for key in ('spotIn','spotOut','shortIn','shortOut','funding')]
                    cost = a*(1+.0015*k)+2*u
                    final = b*(1-.0015*k)+2*u+u*(1-.001*k)-v*(1+.001*k)+flow
                    pnl = 100*(final/cost-1.03**(80/365))
                    self.assertAlmostEqual(pnl,float(r['excessPct']))
                    out[r['expiry'],r['asset']] = pnl
                means = [np.mean([out[d,s] for s in ASSETS]) for d in DATES]
                row = report[mode+'x'+str(k)]
                self.assertAlmostEqual(np.mean(means),row['vs3'][0])
                self.assertAlmostEqual(np.mean([x for x,d in zip(means,DATES) if d>='240101']),row['recent'])


if __name__=='__main__':
    unittest.main()
