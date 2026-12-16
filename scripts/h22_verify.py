"""Cross-check selected correlations, AUC and delayed executions independently."""
from h22_h23 import np,ROOT,REPORT,WINDOWS,context,residuals,events
import json
import math


def verify(mask,panel,start,n,row):
    returns=[]
    orders=0
    for j in range(mask.shape[1]):
        nxt=0
        for offset in np.flatnonzero(mask[:,j]):
            if offset<nxt:
                continue
            orders+=1
            nxt=offset+n
            bars=panel[start+offset+2:start+offset+2+n,j]
            if np.all(np.isfinite(bars[:,0])):
                returns.append(100*(bars[-1,3]*.996/(bars[0,0]*1.004)-1))
    e=row["economics"]
    assert (orders,len(returns))==(e["orders"],e["trades"])
    assert abs(math.fsum(returns)/len(returns)-e["stressPct"])<1e-8


def run():
    p=json.loads((REPORT/"h22-results.json").read_bytes())
    q=json.loads((REPORT/"h23-results.json").read_bytes())
    names=p["data"]["symbols"]
    panel=np.load(ROOT/"panel.npy",mmap_mode="r")
    oi=np.load(ROOT/"oi.npy")
    ok,r,m=context(panel)
    res,sd=residuals(ok,r,m)
    _,i,j,z=events(panel,oi,ok,r,m)
    model=q["model"]
    w=np.asarray(model["coefficients"])
    score=np.sum(np.clip((z-model["mean"])/model["scale"],-5,5)*w[1:],axis=1)+w[0]
    cut=math.log(model["threshold"]/(1-model["threshold"]))
    for y,start,end in WINDOWS:
        pairs=p[y]["pairs"]
        assert pairs and len(set(t["follower"] for t in pairs))==20
        mask=np.zeros_like(ok[start:end-5])
        t=np.arange(start,end-5)
        for link in pairs:
            a,b=names.index(link["leader"]),names.index(link["follower"])
            x=res[t,a]
            future=res[t[:,None]+np.arange(2,6),b].sum(axis=1)
            use=ok[t,a]&ok[t,b]
            full=use&np.isfinite(x+future)
            assert full.sum()==link["n"]
            if link["corr"] is not None:
                assert abs(np.corrcoef(x[full],future[full])[0,1]-link["corr"])<1e-9
            mask[:,b]=use&(x>2*sd[a])&(res[t,b]<x/2)
        verify(mask,panel,start,4,p[y])
        selected=(i>=start)&(i<end-25)
        ids=np.where(selected)[0]
        mask=np.zeros_like(ok[start:end-25])
        signals=ids[score[ids]>=cut]
        mask[i[signals]-start,j[signals]]=True
        verify(mask,panel,start,24,q[y])
        valid=np.all(np.isfinite(panel[i[ids,None]+np.arange(2,26),j[ids,None],0]),axis=1)
        ids=ids[valid]
        up=panel[i[ids]+25,j[ids],3]>panel[i[ids]+2,j[ids],0]
        pos=score[ids][up]
        neg=np.sort(score[ids][~up])
        area=(np.searchsorted(neg,pos,"left")+np.searchsorted(neg,pos,"right")).mean()/(2*len(neg))
        assert abs(area-q[y]["auc"])<1e-9
        print(y,"correlations, trades, AUC verified")


if __name__=="__main__":
    run()
