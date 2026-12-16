import unittest
from h13a3 import allocate,fill,bars,OUT,read,csv,TIMES


class SmallLots(unittest.TestCase):
    def test_rounding(self):
        for x in range(-205,206):
            a,b = allocate(x,[100,10])
            self.assertLessEqual(abs(100*a+10*b-x),5)
            self.assertGreaterEqual(a*b,0)
        self.assertEqual(allocate(-149,[100]),[-1])

    def test_roll(self):
        tape = bars('BMJ5','2025-03-28')
        self.assertEqual([tape[t][2] for t in TIMES],[24,22,8])
        self.assertEqual(fill(6,tape,3)[1],2)
        self.assertEqual(fill(-6,tape,1)[1],-4)

    def test_no_bar(self):
        self.assertEqual(fill(-2,{},3),([],-2))

    def test_records(self):
        cases = read(OUT/'h13a3-results.json')['cases']
        self.assertEqual(len(cases),16)
        with (OUT/'h13a3-orders.csv').open() as f:
            orders = list(csv.DictReader(f))
        with (OUT/'h13a3-daily.csv').open() as f:
            daily = list(csv.DictReader(f))
        for c in cases:
            def same(r):
                return (int(r['capital']),r['mini'],int(r['bars']))==(c['cap'],str(c['mini']),c['bars'])
            group = list(filter(same,orders))
            self.assertEqual(len(group),c['orders'])
            self.assertEqual(sum(int(r['forced']) for r in group),len(c['forced']))
            for r in group:
                actual = int(r['filled'])
                self.assertEqual(actual+int(r['residual']),int(r['wanted']))
                tape = bars(r['code'],r['date'])
                limit = sum(int(tape[t][2])//10 for t in TIMES[:c['bars']] if t in tape)
                self.assertEqual(abs(actual),min(abs(int(r['wanted'])),limit))
            path = list(filter(same,daily))
            self.assertEqual(len(path),741)
            self.assertAlmostEqual((float(path[-1]['nav'])/c['cap']-1)*100,c['total'],places=4)
            self.assertAlmostEqual((float(path[-1]['nav'])-float(path[-1]['passive']))/c['cap']*100,c['vsFund'],places=4)
            for k,n in c['shortage'].items():
                self.assertEqual(sum(float(r['cash'])<float(r['gross'])*int(k)/100 for r in path),n)


if __name__=='__main__':
    unittest.main()
