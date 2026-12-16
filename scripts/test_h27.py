import unittest
from h27 import cycle, REPORT, csv, json


class QuoteTests(unittest.TestCase):
    book = ([(99.,10.)],[(101.,10.)])
    sell = (1,1,-1,99.,15.)
    buy = (2,2,1,101.,20.)

    def test_partial(self):
        x = cycle(self.book,self.book,self.book,[self.sell],1)
        self.assertEqual((x['buy'],x['sell'],x['maker'],x['taker']),(.5,0,495,495))
        self.assertAlmostEqual(x['net'],-495*.0018)

    def test_both(self):
        x = cycle(self.book,self.book,self.book,[self.sell,self.buy],0)
        self.assertEqual((x['gross'],x['taker'],x['marked']),(20,0,20))
        self.assertAlmostEqual(x['net'],18.4)

    def test_reject(self):
        x = cycle(self.book, ([(98,10)],[(99,10)]),self.book,[self.sell],0)
        self.assertEqual((x['rejected'],x['net']),(1,0))

    def test_sale_and_buyback(self):
        x = cycle(self.book,self.book, ([(102,10)],[(103,10)]),[self.buy],1)
        self.assertEqual((x['gross'],x['taker']),(-20,1030))

    def test_depth(self):
        self.assertIsNone(cycle(self.book,self.book, ([(98,1)],[(99,10)]),[self.sell],1))

    def test_records(self):
        report = json.loads((REPORT/'h27-results.json').read_bytes())
        with (REPORT/'h27-cycles.csv').open() as fp:
            rows = list(csv.DictReader(fp))
        self.assertEqual(len(rows),3304)
        for s in ('BTC-USDT','ETH-USDT'):
            for case,stats in report[s].items():
                group = [r for r in rows if r['symbol']==s and r['case']==case and r['status']=='valid']
                self.assertEqual(len(group),stats['valid'])
                for k,fee in [('net',1),('stress',2)]:
                    result = sum(float(r['gross'])-fee*(.0008*float(r['maker'])+.001*float(r['taker'])) for r in group)
                    self.assertAlmostEqual(result,stats[k])
                for r in group:
                    self.assertLessEqual(float(r['gross']),float(r['marked'])+1e-8)


if __name__=='__main__':
    unittest.main()
