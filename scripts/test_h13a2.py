"""Audit output and diagnose lot/volume constraints. No yield ranking."""
import unittest
from h13a2 import OUT,OLD,inputs,fund_data,simulate,fund,read,csv,SIZES,json


class Audit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = read(OUT/'h13a2-results.json')
        cls.base = {r['capital']:r for r in cls.data['records']
                    if not r['tax'] and r['plan']=='base' and r['L']==20}

    def test_calendar(self):
        self.assertEqual(self.data['data']['missing'],[])
        self.assertEqual(len(self.data['records']),80)
        self.assertEqual(sorted(self.base),list(SIZES))

    def test_passive(self):
        d = self.data['data']
        for cap,r in self.base.items():
            n = int(cap/(d['opening']*1.0005))
            self.assertAlmostEqual(cap+n*(d['lastClose']*.9995-d['opening']*1.0005),r['passiveEnd'],places=2)

    def test_units(self):
        spent,vals = fund(100,.5,10,[10,20],.13)
        self.assertAlmostEqual(spent,40.02)
        self.assertAlmostEqual(vals[-1],79.96-(79.96-40.02)*.13)

    def test_accounts(self):
        with (OUT/'h13a2-daily.csv').open() as f:
            data = list(csv.DictReader(f))
        for cap,r in self.base.items():
            rows = [x for x in data if int(x['capital'])==cap]
            self.assertEqual(len(rows),741)
            self.assertEqual(float(rows[-1]['equity']),r['end'])
            for k in (20,30,40):
                self.assertEqual(sum(float(x['rubCash'])<float(x['grossNotional'])*k/100 for x in rows),r['shortageDays'][str(k)])
            self.assertAlmostEqual(min(float(x['rubCash'])-.2*float(x['grossNotional']) for x in rows),r['minFreeRub'],delta=.02)


def diagnose():
    data = inputs()
    quotes = read(OLD/'intraday_2024_2026_10m.json')
    opening,prices,_ = fund_data(data[0][data[-1]:])
    rows = []
    for cap in range(1100000,10000000,100000):
        r,_,_ = simulate(data,quotes,opening,prices,20,cap,'base',0)
        rows.append([cap,r['coverage'],min(r['byMarket'].values()),r['maxOrderPct'],r['minFreeRub'],r['operational']])
    with (OUT/'h13a2-capacity.csv').open('w',newline='') as f:
        w = csv.writer(f)
        w.writerow(['capital','coveragePct','worstMarketPct','largestOrderPct','minFreeRub','passed'])
        w.writerows(rows)
    print('passed',sum(r[-1] for r in rows),'first by coverage',next(r for r in rows if r[1]>=95 and r[2]>=90),
          'last by size',next((r for r in reversed(rows) if r[3]<=10),None))


if __name__=='__main__':
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Audit))
    if not result.wasSuccessful():
        raise SystemExit(1)
    diagnose()
