import unittest
import h13efg as e


class TestExtensions(unittest.TestCase):
    def test_band(self):
        self.assertEqual(e.holds({'a':.3,'b':-.2},{'a':.33,'b':-.18},.1),{'a','b'})
        self.assertFalse(e.holds({'a':.3},{'a':.34},.1))

    def test_exit_reverse_and_cap(self):
        self.assertFalse(e.holds({'a':.5,'b':-.1,'c':0},{'a':.51,'b':.1,'c':.01,'d':-.1},.2))
        self.assertFalse(e.holds(dict.fromkeys('abcd',.5)|{'e':.01},{'a':.5},.1))

    def test_vote(self):
        w={'a':-.45,'b':.1}
        info={'a':{'Fvote':.6,'Ger':False},'b':{'Fvote':-1,'Ger':True}}
        self.assertEqual(e.modify(w,info,'Fvote'),{'a':.27,'b':-.1})
        self.assertEqual(e.modify(w,info,'Ger'),{'a':0,'b':.1})

    def test_directional_strength(self):
        self.assertAlmostEqual(e.adx([(x+2,x,x+1) for x in range(120)]),100)
        self.assertEqual(e.adx([(1,1,1)]*120),0)

    def test_prefix(self):
        d=['2024-01-01']*122
        raw=(d,None,None,{'s':[{'by_date':{d[0]:{'HIGH':2,'LOW':.5,'CLOSE':1}}}]*122},
             {'s':([.01]*122,[.01]*122)},120)
        before=e.states(raw,[0])
        raw[4]['s'][1][120]=-10
        self.assertEqual(before,e.states(raw,[0]))
        self.assertEqual(before[0]['s']['Fvote'],1)

    def test_reference(self):
        rows=list(e.h.csv.DictReader((e.h.OUT/'h13efg.csv').read_text().splitlines()))
        self.assertEqual(len(rows),176)
        self.assertEqual(len({tuple(r[k] for k in ('model','cap','bps','tax','rule')) for r in rows}),176)
        self.assertAlmostEqual(float(rows[0]['end']),466796.469,places=2)


if __name__=='__main__':
    unittest.main()
