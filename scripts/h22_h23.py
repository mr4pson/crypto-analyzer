"""H22 and H23 frozen shared out-of-time diagnostics. No account or orders."""
import os
os.environ["OPENBLAS_NUM_THREADS"]="1"
from h22_panel import np,ROOT,BOUNDS,FIRST,h
from h20 import rolling,spaced,forward
from scipy.special import expit
from scipy.optimize import minimize
from scipy.stats import rankdata
from datetime import datetime,timezone
from pathlib import Path
import json
import csv

REPORT=Path("docs/research")
WINDOWS=list(zip(("2024","2025","2026"),BOUNDS,BOUNDS[1:]))
MONTH=np.array([datetime.fromtimestamp((FIRST+i*h.HOUR)/1000,timezone.utc).month
                for i in range(BOUNDS[-1])])


def lag(x,n):
    y=np.full_like(x,np.nan)
    y[n:]=x[:-n]
    return y


def context(panel):
    c=panel[:,:,3]
    ret=np.log(c/lag(c,1))
    v=panel[:,:-2,4]
    ok=(rolling(np.isfinite(v),169)==169)&(rolling(v,24)>=1e6)
    market=np.full(len(ret),np.nan)
    good=(ok.sum(1)>=20)
    market[good]=np.nanmedian(np.where(ok[good],ret[good,:-2],np.nan),axis=1)
    return ok,ret,market


def residuals(ok,ret,market):
    x=np.column_stack([np.ones(len(market)),ret[:,-2],market])
    y=ret[:,:-2]
    out=np.full_like(y,np.nan)
    std=np.full(y.shape[1],np.nan)
    period=(np.arange(len(x))>=BOUNDS[0])&(np.arange(len(x))<BOUNDS[1])
    for j in range(len(std)):
        mask=period&ok[:,j]&np.isfinite(x).all(1)&np.isfinite(y[:,j])
        if mask.sum()<3000:
            continue
        beta=np.linalg.lstsq(x[mask],y[mask,j],rcond=None)[0]
        out[:,j]=y[:,j]-x@beta
        std[j]=out[mask,j].std()
    return out,std


def corrgrid(a,b,minimum):
    # Pairwise deletion, no filling missing returns with zero.
    ma=np.isfinite(a).astype(float)
    mb=np.isfinite(b).astype(float)
    a=np.nan_to_num(a)
    b=np.nan_to_num(b)
    count=ma.T@mb
    n=np.maximum(1,count)
    x=a.T@mb
    y=ma.T@b
    varx=(a*a).T@mb-x*x/n
    vary=ma.T@(b*b)-y*y/n
    cov=a.T@b-x*y/n
    valid=(count>=minimum)&(varx>0)&(vary>0)
    np.fill_diagonal(valid,False)
    corr=np.divide(cov,np.sqrt(np.maximum(0,varx*vary)),where=valid,out=np.full_like(n,np.nan))
    return corr,count


def select(corr):
    chosen=[]
    used=set()
    for flat in np.argsort(-corr.ravel(),kind="stable"):
        i,j=map(int,np.unravel_index(flat,corr.shape))
        if not corr[i,j]>0:
            break
        if j not in used:
            used.add(j)
            chosen.append((i,j))
        if len(chosen)==20:
            break
    if len(chosen)!=20:
        raise ValueError("Too few unique followers")
    return chosen


def pnl(gross,fee=.004):
    return gross*(1-fee)/(1+fee)-1


def months_ci(main,months,blocks,ctl=None,ctl_months=None):
    idx=np.random.default_rng(2223).integers(0,blocks,(10000,blocks))
    def sample(x,m):
        s=np.bincount(m-1,weights=x,minlength=blocks)
        n=np.bincount(m-1,minlength=blocks)
        num=s[idx].sum(1)
        den=n[idx].sum(1)
        return np.divide(num,den,out=np.full_like(num,np.nan),where=den>0)
    stats=sample(main,months)
    if ctl is not None:
        stats-=sample(ctl,ctl_months)
    if not np.isfinite(stats).all():
        return None
    return np.percentile(100*stats,[5,95]).tolist()


def economics(mask,gross,times,hold,blocks,paired=None,baseline=None):
    entries=spaced(mask,hold)
    complete=entries&np.isfinite(gross)
    g=gross[complete]
    p=pnl(g)
    months=times[np.where(complete)[0]]
    if paired is not None:
        valid=complete&np.isfinite(paired)
        c=pnl(paired[valid])
        cm=times[np.where(valid)[0]]
        diff=pnl(gross[valid])-c
        ci=months_ci(diff,cm,blocks)
        delta=100*diff.mean()
        missing=int(complete.sum()-valid.sum())
    else:
        valid=spaced(baseline,hold)&np.isfinite(gross)
        c=pnl(gross[valid])
        cm=times[np.where(valid)[0]]
        ci=months_ci(p,months,blocks,c,cm)
        delta=100*(p.mean()-c.mean())
        missing=0
    k=int(np.ceil(.05*len(p)))
    ordered=np.sort(p)
    lost=int(entries.sum()-complete.sum())
    return dict(orders=int(entries.sum()),trades=len(p),unresolved=lost,missingControl=missing,
                grossPct=100*(g.mean()-1),basePct=100*pnl(g,.002).mean(),stressPct=100*p.mean(),
                stressCI=months_ci(p,months,blocks),controlTrades=len(c),controlStressPct=100*c.mean(),
                deltaPP=delta,deltaCI=ci,trimmedPct=100*ordered[:-k].mean(),
                top5ContributionPP=100*ordered[-k:].sum()/len(p),
                lossMissingPct=100*(p.sum()-lost)/entries.sum(),winPct=100*np.mean(p>0))


def outcome(panel,start,end,n):
    op=panel[start+2:end,:-2,0]
    cl=panel[start+2:end,:-2,3]
    ratio=cl[n-1:]/op[:len(op)-n+1]
    return np.where(np.isfinite(forward(op,n,np.maximum)),ratio,np.nan)


def paired_control(gross,eligible,leaders,followers):
    x=np.where(eligible&np.isfinite(gross),gross,0.)
    s=x.sum(1)[:,None]-x[:,leaders]-x[:,followers]
    n=(x>0).sum(1)[:,None]-(x[:,leaders]>0)-(x[:,followers]>0)
    return np.divide(s,n,where=n>0,out=np.full_like(s,np.nan))


def pairs(panel,ok,ret,market,names):
    res,sd=residuals(ok,ret,market)
    output={}
    for year,start,end in WINDOWS:
        stop=end-5
        use=ok[start:stop]
        x=np.where(use,res[start:stop],np.nan)
        y=np.where(use,sum(res[start+k:stop+k] for k in range(2,6)),np.nan)
        corr,count=corrgrid(x,y,3000 if year=="2024" else 500)
        if year=="2024":
            chosen=select(corr)
            leaders,followers=map(list,zip(*chosen))
        def val(v):
            return float(v) if np.isfinite(v) else None
        rows=[dict(leader=names[i],follower=names[j],n=int(count[i,j]),corr=val(corr[i,j]),
                   reverse=val(corr[j,i])) for i,j in chosen]
        present=[z["corr"] for z in rows if z["corr"] is not None]
        mask=(x[:,leaders]>2*sd[leaders])&(x[:,followers]<.5*x[:,leaders])
        gross=outcome(panel,start,end,4)
        control=paired_control(gross,use,leaders,followers)
        times=MONTH[start+2:stop+2]
        stats=economics(mask,gross[:,followers],times,4,int(times.max()),paired=control)
        output[year]=dict(totalCandidates=int(np.isfinite(corr).sum()),available=len(present),
                          positive=sum(z>0 for z in present),median=float(np.median(present)),
                          strongerReverse=sum(z["reverse"]>z["corr"] for z in rows
                                              if z["corr"] is not None and z["reverse"] is not None),
                          pairs=rows,economics=stats)
    return output

COLUMNS=("logTurnover","logTrades","taker","closePosition","r1","r6","r24","abs24",
         "relative24","btc1","btc24","eth1","eth24","oiBTC","oiETH","missingBTC","missingETH")


def events(panel,oi,ok,ret,market):
    v=panel[:,:-2,4]
    cnt=panel[:,:-2,5]
    avg=lag(rolling(v,168),1)/168
    ac=lag(rolling(cnt,168),1)/168
    m24=rolling(market,24)
    ready=(rolling(np.isfinite(market),24)==24)
    raw=ok&(v>=3*avg)
    i,j=np.where(raw&ready[:,None])
    c=panel[:,:,3]
    def r24(col):
        return np.log(c[i,col]/c[i-24,col])
    width=panel[i,j,1]-panel[i,j,2]
    fraction=np.divide(c[i,j]-panel[i,j,2],width,out=np.full(len(i),.5),where=width>0)
    z=np.column_stack([np.log(v[i,j]/avg[i,j]),np.log(cnt[i,j]/ac[i,j]),
        panel[i,j,6]/v[i,j],fraction,ret[i,j],np.log(c[i,j]/c[i-6,j]),r24(j),
        rolling(np.abs(ret[:,:-2]),24)[i,j],r24(j)-m24[i],ret[i,-2],r24(-2),
        ret[i,-1],r24(-1),np.nan_to_num(oi[i]),~np.isfinite(oi[i])])
    good=np.isfinite(z).all(1)
    return raw,i[good],j[good],z[good]


def design(z,mu,sigma):
    return np.column_stack([np.ones(len(z)),np.clip((z-mu)/sigma,-5,5)])


def fit(z,y):
    mu=z.mean(0)
    sigma=z.std(0)
    sigma[sigma<1e-10]=1.
    x=design(z,mu,sigma)
    def loss(w):
        logits=x@w
        cost=(np.logaddexp(0,logits)-y*logits).mean()+.001*(w[1:]@w[1:])
        grad=(x.T@(expit(logits)-y))/len(y)
        grad[1:]+=.002*w[1:]
        return cost,grad
    result=minimize(loss,np.zeros(x.shape[1]),method="L-BFGS-B",jac=True,
                    options=dict(ftol=1e-12,gtol=1e-8,maxiter=300))
    if not result.success:
        raise ValueError(result.message)
    w=result.x
    return mu,sigma,w,float(np.percentile(expit(x@w),90))


def auc(pred,y):
    n=y.sum()
    return float((rankdata(pred)[y].sum()-n*(n+1)/2)/(n*(len(y)-n)))


def classifier(panel,oi,ok,ret,market):
    raw,i,j,z=events(panel,oi,ok,ret,market)
    output={}
    for year,start,end in WINDOWS:
        stop=end-25
        gross=outcome(panel,start,end,24)
        idx=(i>=start)&(i<stop)
        t,a=i[idx]-start,j[idx]
        g=gross[t,a]
        valid=np.isfinite(g)
        y=g[valid]>1
        if year=="2024":
            mu,sigma,w,threshold=fit(z[idx][valid],y)
            output["model"]=dict(names=COLUMNS,mean=mu.tolist(),scale=sigma.tolist(),
                                 coefficients=w.tolist(),threshold=threshold)
        pred=expit(design(z[idx],mu,sigma)@w)
        chosen=pred>=threshold
        top=chosen[valid]
        base=np.zeros_like(gross,dtype=bool)
        base[t,a]=True
        signal=np.zeros_like(base)
        signal[t,a]=chosen
        times=MONTH[start+2:stop+2]
        stats=economics(signal,gross,times,24,int(times.max()),baseline=base)
        output[year]=dict(allSurges=int(raw[start:stop].sum()),scored=len(pred),
                    full=int(valid.sum()),chosen=int(chosen.sum()),chosenFull=int(top.sum()),
                    oiPartial=int(np.any(z[idx,-2:]>0,axis=1).sum()),
                    auc=auc(pred[valid],y),upPct=100*y.mean(),topUpPct=100*y[top].mean(),
                    meanPrediction=float(pred[valid].mean()),topPrediction=float(pred[valid][top].mean()),
                    economics=stats)
    return output


def passes(row):
    e=row["economics"]
    return bool(e["trades"]>=100 and not e["missingControl"] and e["stressCI"] and e["deltaCI"]
                and min(e["stressCI"][0],e["deltaCI"][0])>0
                and min(e["trimmedPct"],e["lossMissingPct"])>=0
                and (row["positive"]>=15 if "positive" in row else row["auc"]>.5))


def run():
    panel=np.load(ROOT/"panel.npy",mmap_mode="r")
    oi=np.load(ROOT/"oi.npy")
    meta=json.loads((ROOT/"panel.json").read_bytes())
    ok,ret,market=context(panel)
    audit={}
    for year,start,end in WINDOWS:
        active=ok[start:end]
        audit[year]=dict(eligibleAssets=int(active.any(0).sum()),eligibleHours=int(active.sum()),
                         missingOI=(~np.isfinite(oi[start:end])).sum(0).tolist())
    studies={"H22":pairs(panel,ok,ret,market,meta["symbols"]),"H23":classifier(panel,oi,ok,ret,market)}
    table=[]
    for name,output in studies.items():
        output["pass"]=all(passes(output[y]) for y in ("2025","2026"))
        for y,_,_ in WINDOWS:
            row=output[y]
            e=row["economics"]
            table.append(dict(study=name,year=y,**{k:v for k,v in row.items() if k not in ("pairs","economics")},**e))
            print(name,y,e["trades"],e["stressPct"])
        output["data"]=meta
        output["coverage"]=audit
        (REPORT/(name.lower()+"-results.json")).write_text(json.dumps(output,indent=2,allow_nan=False)+"\n")
    with (REPORT/"h22-h23-summary.csv").open("w",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(dict.fromkeys(k for row in table for k in row)),lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)


if __name__=="__main__":
    run()
