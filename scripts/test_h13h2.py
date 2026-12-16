import unittest
from h13h2 import execute,limit_goal,gross,h


class TestCash(unittest.TestCase):
    def test_limit_rounds_down(self):
        target,gap = limit_goal({},dict(a=-5,b=5),dict(a=100,b=100),210,.001)
        self.assertEqual(target,dict(a=-2,b=2))
        self.assertAlmostEqual(gap,141)

    def test_release_next_bar(self):
        q = {'10:10':[100,100,100]}
        args = (dict(a=1),dict(a=0,b=1),dict(a=100,b=100),36,.001)
        end,_ = execute(*args,dict(a=q,b=q))
        self.assertEqual(end,{})
        end,_ = execute(*args,dict(a=q,b={**q,'10:20':[100,100,10]}))
        self.assertEqual(end,{'b':1})

    def test_exit_even_if_underfunded(self):
        end,t = execute(dict(a=-4),dict(a=4),dict(a=100),5,.001,
                        {'a':{'10:10':[101,99,100]}})
        self.assertFalse(end)
        self.assertEqual(t,[('a',4,100)])

    def test_participation(self):
        end,t = execute({},dict(a=-6),dict(a=100),500,.001,
                        {'a':{'10:10':[101,99,29],'10:20':[102,98,19]}})
        self.assertEqual(end,{'a':-3})
        self.assertEqual(gross(end,dict(a=100)),300)

    def test_unrestricted_matches_original(self):
        import h13h2 as mod
        from unittest.mock import patch
        data,_ = h.prepare()
        raw = h.inputs()
        plans = h.read(h.OUT/'h13d-results.json')['plans']
        wf = h.weekly_factory(raw,data)
        op = mod.openings()
        with patch.object(mod,'RATE',0):
            for m,k in [('A','positive12'),('B','pnl12')]:
                weights,_ = wf(plans[k],m=='A')
                def fund():
                    return mod.Reserve('dyn',.13,op)
                control = mod.run_case((*data[:3],weights,*data[4:]),500000,True,3,
                                       tax=.13,quick=True,reserve=fund())[0]
                hist = mod.replay(data,weights,500000,.0006,.13,fund(),False,{})[0]
                for a,b in zip(control,hist,strict=True):
                    self.assertAlmostEqual(a[1],b[1],places=2,msg=a[0])

    def test_matrix(self):
        with (h.OUT/'h13h2.csv').open() as f:
            rows = list(h.csv.DictReader(f))
        self.assertEqual(len(rows),32)
        for r in rows:
            self.assertLessEqual(int(r['days30']),int(r['days35']))
            if r['mode']=='wait':
                self.assertEqual(int(r['attempts']),0)


if __name__=='__main__':
    unittest.main()
