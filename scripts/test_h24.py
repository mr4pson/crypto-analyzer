import unittest
from h24 import (np, portfolio, select, shuffled, ROOT, REPORT, START, END, D, N, json, csv, date)


class TestH24(unittest.TestCase):
    def test_priority_and_unlock(self):
        t,a,_ = select([2,2,2,3,25,26],[4,4,5,6,6,4],2)
        self.assertEqual(list(a),[4,5,4])
        self.assertEqual(list(t),[2,2,26])

    def test_shuffling(self):
        t = np.array([2,2,26,34,N-24])
        u = shuffled(t,np.array([0,1,0,1,0]),np.random.default_rng(42))
        self.assertTrue(len(u)==5 and min(u)>=2 and max(u)<=N-24)
        self.assertTrue(np.all(u[2:]>=u[:-2]+24))

    def test_costs_and_cash(self):
        p = np.ones((50,2,4))
        nav,_,size,_,_ = portfolio(p,np.array([2,2,26]),np.array([0,1,1]),2,.004)
        f = .996/1.004
        np.testing.assert_allclose(size,[5000,5000,5000*f])
        self.assertAlmostEqual(nav[-1],5000*f*(1+f))

    def test_missing(self):
        p = np.ones((26,2,4))
        p[2,0,0] = p[5,1,3] = np.nan
        nav,_,_,miss,lost = portfolio(p,np.array([2,2]),np.array([0,1]),2,0)
        self.assertEqual((miss,lost,nav[4],nav[-1]),(1,1,10000,5000))

    def test_ledger(self):
        p = np.load(ROOT/'panel.npy', mmap_mode='r')[START:END]
        symbols = json.loads((ROOT/'panel.json').read_bytes())['symbols']
        with (REPORT/'h24-trades.csv').open() as f:
            entries = {}
            for r in csv.DictReader(f):
                t = (date.fromisoformat(r['dateUTC'])-D).days*24+int(r['hourUTC'])
                entries.setdefault(t,[]).append((symbols.index(r['symbol']),float(r['stressSize']),float(r['stressPnL'])))
        with (REPORT/'h24-daily.csv').open() as f:
            rows = list(csv.DictReader(f))
        for fee, col in [(0,'gross'),(.002,'baseUSDT'),(.004,'stressUSDT')]:
            cash, positions = 10000., {}
            for t in range(N):
                for a, nominal, gain in entries.get(t,[]):
                    self.assertNotIn(a,positions)
                    self.assertLess(len(positions),10)
                    stake = cash/(10-len(positions))
                    if fee == .004:
                        self.assertAlmostEqual(stake,nominal)
                    positions[a] = (t+23,stake/(1+fee)/p[t,a,0],stake,gain)
                    cash -= stake
                mark = 0.
                for a,(end,qty,stake,gain) in list(positions.items()):
                    value = qty*p[t,a,3]
                    if t == end:
                        cash += value*(1-fee)
                        del positions[a]
                        if fee == .004:
                            self.assertAlmostEqual(value*(1-fee)-stake,gain)
                    else:
                        mark += value
                if t%24 == 23 and fee:
                    self.assertAlmostEqual(cash+mark,float(rows[t//24][col]),places=5)
                if t == 8759:
                    year = cash+mark
            self.assertFalse(positions)
            print(col,year,cash)


if __name__ == '__main__':
    unittest.main()

