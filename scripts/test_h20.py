import unittest
from h20 import windows,np,forward,flags,compare,economics,spaced,block_ci


class EventTests(unittest.TestCase):
    def test_windows(self):
        x=np.arange(370,dtype=float).reshape(185,2)
        x[7,1]=np.nan
        for n in (1,4,24,168):
            for fn in (np.maximum,np.minimum):
                expected=np.array([fn.reduce(x[i:i+n]) for i in range(len(x)-n+1)])
                np.testing.assert_equal(forward(x,n,fn),expected)

    def test_prior_only(self):
        data=np.ones((180,1,7))
        data[:,:,4]=100000
        data[168,0,4]=300000
        ok,features=flags(data)
        self.assertFalse(ok[167,0])
        self.assertTrue(ok[168,0] and features[0][168,0])
        data[169:]*=300
        self.assertTrue(flags(data)[1][0][168,0])
        data[100,0]=np.nan
        self.assertFalse(flags(data)[0][168,0])

    def test_nonoverlap(self):
        mask=np.ones((51,2),dtype=bool)
        mask[:2,1]=False
        out=spaced(mask,24)
        self.assertEqual(list(np.where(out[:,0])[0]),[0,24,48])
        self.assertEqual(list(np.where(out[:,1])[0]),[2,26,50])

    def test_synchronous(self):
        ok=np.ones((2,3),bool)
        flag=np.array([[1,1,0],[1,0,0]],bool)
        hit=np.array([[0,1,1],[1,0,0]],bool)
        row=compare(ok,flag,ok,hit,~hit,np.array([1,1]),False)
        self.assertEqual(row["upPct"],row["upControlPct"])
        self.assertAlmostEqual(row["upPct"],200/3)

    def test_incomplete(self):
        ok=np.ones((74,1),bool)
        valid=ok.copy()
        valid[24]=False
        out=economics(ok,valid,np.ones_like(ok,float),None,False)
        self.assertEqual((out["orders"],out["complete"],out["unresolved"]),(4,3,1))
        self.assertLess(out["missingLossPct"],-25)
        self.assertLess(out["stressPct"],out["basePct"])

    def test_bootstrap(self):
        self.assertEqual(block_ci(np.ones(12),np.ones(12),np.arange(1,13)),[100,100])

    def test_latency(self):
        x=np.arange(1,10,dtype=float).reshape(-1,1)
        entry,high,low,ratio=windows(x,x,x,x,0,len(x),4)
        self.assertEqual((entry[0,0],low[0,0],high[0,0],ratio[0,0]),(3,3,6,2))
        self.assertEqual(high[-1,0],9)
