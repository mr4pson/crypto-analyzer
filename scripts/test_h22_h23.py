import unittest
from h22_panel import delayed
from h22_h23 import (np,corrgrid,select,auc,fit,design,months_ci,outcome,paired_control,
                     economics,residuals,BOUNDS,events,context,passes)


class ResearchTests(unittest.TestCase):
    def test_corr(self):
        r=np.random.default_rng(42)
        x,y=r.normal(size=(2,100,4))
        x[::5,1]=np.nan
        y[::3,3]=np.nan
        matrix,n=corrgrid(x,y,30)
        for i in range(4):
            for j in range(4):
                if i==j:
                    self.assertTrue(np.isnan(matrix[i,j]))
                    continue
                mask=np.isfinite(x[:,i]+y[:,j])
                self.assertEqual(n[i,j],mask.sum())
                self.assertAlmostEqual(matrix[i,j],np.corrcoef(x[mask,i],y[mask,j])[0,1])

    def test_unique(self):
        r=np.random.default_rng(3).uniform(size=(24,24))
        np.fill_diagonal(r,np.nan)
        pairs=select(r)
        self.assertEqual(len(set(j for _,j in pairs)),20)
        for i,j in pairs:
            self.assertEqual(i,np.nanargmax(r[:,j]))

    def test_oi(self):
        raw=np.arange(1,12*36+1,dtype=float)
        before=delayed(raw)
        raw[12*25+1:]=99999
        np.testing.assert_equal(before[:26],delayed(raw)[:26])
        raw[12*25-12:12*25+1]=np.nan
        self.assertTrue(np.isnan(delayed(raw)[25]))

    def test_delayed_entry(self):
        z=np.broadcast_to(np.arange(1,41,dtype=float)[:,None,None],(40,3,7)).copy()
        for h in (4,24):
            result=outcome(z,0,40,h)
            self.assertEqual(result[0,0],(2+h)/3)
            self.assertEqual(result[-1,0],40/(40-h+1))
        z[3,0]=np.nan
        self.assertTrue(np.isnan(outcome(z,0,40,4)[0,0]))

    def test_control(self):
        g=np.array([[2.,1.,.8,1.4],[2.,1.,np.nan,1.4]])
        np.testing.assert_allclose(paired_control(g,np.ones_like(g,bool),[0],[1])[:,0],[1.1,1.4])

    def test_fit(self):
        x=np.arange(100,dtype=float)[:,None]
        y=x[:,0]>49
        m,s,w,t=fit(x,y)
        self.assertAlmostEqual(m[0],49.5)
        self.assertEqual(auc(design(x,m,s)@w,y),1.)
        self.assertEqual(auc(np.ones(100),y),.5)
        self.assertGreater(t,.5)

    def test_residuals_no_refit(self):
        n=BOUNDS[1]+40
        r=np.random.default_rng(44)
        a=r.normal(size=(n,4))
        m=r.normal(size=n)
        ok=np.ones((n,2),bool)
        x,sd=residuals(ok,a,m)
        a[-30:]*=50
        y,sd2=residuals(ok,a,m)
        np.testing.assert_allclose(sd,sd2)
        np.testing.assert_allclose(x[:-30],y[:-30])

    def test_classifier_causal(self):
        n=230
        a=np.ones((n,24,7))
        a[:,:,4]=1e5
        a[200,:,4]=5e5
        oi=np.zeros((n,2))
        x=events(a,oi,*context(a))
        a[201:]*=2
        y=events(a,oi,*context(a))
        self.assertEqual(len(x[1]),22)
        np.testing.assert_equal(x[3],y[3][y[1]<=200])

    def test_missing_outcome(self):
        g=np.ones((40,1))
        g[0]=np.nan
        ok=np.ones_like(g,bool)
        e=economics(ok,g,np.ones(40,int),4,1,baseline=ok)
        self.assertEqual(e["trades"],9)
        self.assertEqual(e["unresolved"],1)
        self.assertLess(e["lossMissingPct"],-10)
        self.assertFalse(passes(dict(economics=e,auc=.6)))
        self.assertEqual(e["deltaCI"],[0.,0.])
