"""H28 verification and explicitly post-hoc diagnostics, without rematching."""
from h28 import REPORT, np, csv, json, match, events, DAYS
import unittest


class Tests(unittest.TestCase):
    def test_timing(self):
        op = np.ones(60)
        close = op.copy()
        close[4] = .9
        op[6],op[36] = 100,103
        amounts = np.zeros((12,2))
        amounts[0,0] = 10000
        rows = list(events(DAYS[0],'BTCUSDT',op,close,amounts,[{1,2,3}]+[set()]*11))
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['entryMinute'],6)
        self.assertAlmostEqual(rows[0]['gross'],3)

    def test_thresholds(self):
        a = np.array([[9999,0],[10000,10000],[11000,0],[10000,0]])
        self.assertEqual(list(match([-.1]*4,a,[{1,2,3}]*2+[{1,2},{1,2,3}])),[(3,None)])

    def test_spacing(self):
        a = np.zeros((21,2))
        a[[0,5,6],0] = 20000
        stamps = [{1,2,3} if x[0] else set() for x in a]
        self.assertEqual(list(match([-.2]*21,a,stamps)),[(0,12),(6,18)])

    def test_output(self):
        with (REPORT/'h28-events.csv').open() as fp:
            rows = list(csv.DictReader(fp))
        summary = json.loads((REPORT/'h28-results.json').read_bytes())
        times = {}
        for r in rows:
            group = times.setdefault((r['day'],r['symbol']),[])
            group.append(int(r['entryMinute']))
            self.assertLess(float(r['move']),0)
            self.assertGreaterEqual(float(r['sellUSDT']),10000)
            self.assertGreaterEqual(int(r['timestamps']),3)
            for k,fee in [('net',.0015),('stress',.003)]:
                cost = float(r['entry'])*(1+fee)
                gain = float(r['exit'])*(1-fee)-cost
                self.assertAlmostEqual(100*gain/cost,float(r[k]))
            if r['delta']:
                group.append(int(r['controlMinute']))
                self.assertLessEqual(abs(float(r['move'])-float(r['controlMove'])),.15)
                self.assertAlmostEqual(float(r['delta']),float(r['stress'])-float(r['controlStress']))
        for g in times.values():
            self.assertTrue(all(np.diff(sorted(g))>=30))
        self.assertEqual(len(rows),summary['n'])
        self.assertEqual(sum(bool(r['delta']) for r in rows),summary['pairs'])


def diagnostics():
    with (REPORT/'h28-events.csv').open() as fp:
        rows = list(csv.DictReader(fp))
    pairs = [r for r in rows if r['delta']]
    near = [r for r in pairs if abs(float(r['move'])-float(r['controlMove']))<=.02]
    out = {}
    for key,group,field in [('all',rows,'net'),('pairs',pairs,'delta'),('near',near,'delta')]:
        vals = [[float(r[field]) for r in group if r['day']==str(d)] for d in DAYS]
        days = np.array([np.mean(v) for v in vals if v])
        idx = np.random.default_rng(28).integers(0,len(days),(10000,len(days)))
        out[key] = dict(n=len(group),days=len(days),positiveDays=int(sum(days>0)),
                        byEvent=float(np.mean([float(r[field]) for r in group])),
                        equalDays=days.mean(),ci90=np.percentile(days[idx].mean(1),[5,95]).tolist())
    print(out)
    (REPORT/'h28-diagnostic.json').write_text(json.dumps(out,indent=2)+'\n')


if __name__=='__main__':
    result = unittest.TextTestRunner().run(unittest.defaultTestLoader.loadTestsFromTestCase(Tests))
    if not result.wasSuccessful():
        raise SystemExit(1)
    diagnostics()
