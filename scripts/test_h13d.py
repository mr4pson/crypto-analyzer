import unittest
from h13d import pick,plan,OUT,read,csv,CPI, date,CAPS
from statistics import mean


class TestSelection(unittest.TestCase):
    def test_return_and_drop(self):
        months = ['2024-01','2024-02','2024-03']
        ranks = {m:{'a':dict(pnl=x),'b':dict(pnl=1)} for m,x in zip(months,[2,-1,2])}
        self.assertEqual(list(plan(months,ranks,'pnl',1).values()),[['a','b'],['b'],['a','b']])
        self.assertEqual(list(plan(months,ranks,'pnl',12).values()),[['a','b']]*3)

    def test_order(self):
        table = {s:dict(pnl=p,stable=k) for s,p,k in [('a',3,2),('b',2,5),('c',1,5),('d',-1,8),('e',4,1)]}
        self.assertEqual(pick(table,'stable'),['b','c','a'])
        self.assertEqual(pick(table,'pnl'),['e','a','b'])

    def test_accounting(self):
        report = read(OUT/'h13d-results.json')
        with (OUT/'h13d-daily.csv').open() as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(len(rows),741)
        years = (date.fromisoformat(rows[-1]['date'])-date.fromisoformat(rows[0]['date'])).days/365
        for r in report['rows']:
            if r['rule'] not in ('all','pnl12','pnl12_raw'):
                continue
            prefix = str(r['cap'])+'_'+str(r['bps'])+'_'
            balance = float(rows[-1][prefix+r['rule']])
            self.assertLess(abs(balance-r['end']),.01)
            self.assertAlmostEqual((balance/CPI/r['cap'])**(1/years),r['real']/100+1,places=6)
            self.assertAlmostEqual((float(rows[-1][prefix+'fund'])/CPI/r['cap'])**(1/years),
                                   r['fundReal']/100+1,places=6)

    def test_controls(self):
        report = read(OUT/'h13d-results.json')
        self.assertEqual(len(report['rows']),108)
        with (OUT/'h13d-random.csv').open() as fp:
            controls = list(csv.DictReader(fp))
        for r in report['rows']:
            if r['rule']!='pnl12':
                continue
            sample = sorted(float(x['real']) for x in controls if int(x['cap'])==r['cap'] and int(x['bps'])==r['bps'])
            self.assertEqual(len(sample),200)
            self.assertAlmostEqual(r['p95'],sample[189]*.95+sample[190]*.05)
            self.assertEqual(r['asGood'],sum(s>=r['real'] for s in sample))


if __name__=='__main__':
    unittest.main()
