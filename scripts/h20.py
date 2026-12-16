"""Prespecified Binance hourly spot event study. UTC bars indexed by open time."""
from pathlib import Path
import sys
import json
import hashlib
from datetime import datetime,timezone
sys.path.insert(0,"tmp/h8-packages")
import numpy as np
import h12_data as h
from h20_data import ROOT

NAMES=("volume","trades","momentum","buyers","squeeze")
HORIZONS=((1,.05),(4,.1),(24,.2),(168,.5))
OFFSET=31*24
T=(h.END-h.START)//h.HOUR+OFFSET


def load():
    catalog=json.loads((ROOT/"catalog.json").read_bytes())
    h.ROOT=ROOT
    digest=hashlib.sha256()
    series=[]
    manifest={}
    for sym,ms in catalog.items():
        if h.MONTHS[0] not in ms:
            manifest[sym]=dict(status="noDecember")
            continue
        a=np.full((T,7),np.nan)
        for month in ms:
            name=Path(h.key(sym,"spot",month)).name
            check=(ROOT/"spot"/(name+".CHECKSUM")).read_text().split()[0]
            digest.update((name+check).encode())
            for row in h.rows(sym,"spot",month):
                idx,rem=divmod(h.stamp(row[0])-h.START,h.HOUR)
                i=idx+OFFSET
                if rem or not 0<=i<T or not np.isnan(a[i,0]):
                    raise ValueError((sym,month,i))
                a[i]=[float(row[k]) for k in (1,2,3,4,7,8,10)]
        good=np.isfinite(a).all(axis=1)&(a[:,:6]>0).all(axis=1)&(a[:,6]>=0)&(a[:,1]>=np.maximum(a[:,0],a[:,3]))&(a[:,2]<=np.minimum(a[:,0],a[:,3]))
        if not good[OFFSET-1]:
            manifest[sym]=dict(status="inactiveDecember")
            continue
        a[~good]=np.nan
        manifest[sym]=dict(status="included",validHours=int(good[OFFSET:].sum()),months=len(ms),
                           lastValid=datetime.fromtimestamp((h.START+(np.where(good)[0][-1]-OFFSET)*h.HOUR)/1000,timezone.utc).isoformat())
        series.append(a)
    return np.stack(series,axis=1),manifest,digest.hexdigest()


def rolling(x,n):
    total=np.cumsum(np.nan_to_num(x),axis=0,dtype=np.float64)
    total[n:]=total[n:]-total[:-n]
    total[:n-1]=0
    return total


def flags(data):
    op,hi,lo,cl,v,count,taker=np.moveaxis(data,2,0)
    valid=np.isfinite(op)
    ok=(rolling(valid,169)==169)&(rolling(v,24)>=1e6)
    def surge(x):
        return x>=3*np.roll(rolling(x,168),1,axis=0)/168
    r=cl/np.roll(cl,1,axis=0)-1
    def vol(n):
        return np.sqrt(np.maximum(0,rolling(r*r,n)/n-(rolling(r,n)/n)**2))
    return ok,[surge(v),surge(count),cl/np.roll(cl,24,axis=0)>=1.05,
               taker/v>=.6,vol(24)<=.7*vol(168)]


def forward(x,n,fn):
    # Prefix/suffix extrema within blocks, no future information in flags.
    pad=(-len(x))%n
    shaped=np.pad(x,((0,pad),(0,0)),constant_values=np.nan).reshape(-1,n,x.shape[1])
    pre=fn.accumulate(shaped,axis=1).reshape(-1,x.shape[1])
    post=fn.accumulate(shaped[:,::-1],axis=1)[:,::-1].reshape(-1,x.shape[1])
    k=len(x)-n+1
    return fn(post[:k],pre[n-1:n-1+k])


def block_ci(values,weights,months):
    sums=np.bincount(months,weights=values,minlength=13)[1:]
    ns=np.bincount(months,weights=weights,minlength=13)[1:]
    draw=np.random.default_rng(2021).integers(0,12,(10000,12))
    denom=ns[draw].sum(axis=1)
    if not np.all(denom>0):
        return None
    return np.percentile(100*sums[draw].sum(axis=1)/denom,[5,95]).tolist()


def rate(num,den):
    return float(100*num/den) if den else None


def compare(eligible,flag,complete,up,down,months,ci):
    selected=eligible&flag
    full=selected&complete
    control=eligible&~flag&complete
    n=full.sum(axis=1)
    c=control.sum(axis=1)
    match=c>0
    weights=n*match
    den=weights.sum()
    hits=full&up
    out=dict(signals=int(selected.sum()),complete=int(n.sum()),matched=int(den),
             up=int(hits.sum()),precision=rate(hits.sum(),n.sum()),
             recall=rate(hits.sum(),(up&complete&eligible).sum()))
    for name,y in (("up",up),("down",down)):
        x=(full&y).sum(axis=1)*match
        ref=(control&y).sum(axis=1)*weights/np.maximum(1,c)
        out[name+"Pct"]=rate(x.sum(),den)
        out[name+"ControlPct"]=rate(ref.sum(),den)
        if ci and name=="up":
            out["diffCIpp"]=block_ci(x-ref,weights,months)
    return out


def spaced(mask,n):
    out=np.zeros_like(mask)
    free=np.zeros(mask.shape[1],dtype=int)
    for i in range(len(mask)):
        out[i]=take=mask[i]&(free<=i)
        free[take]=i+n
    return out


def economics(mask,complete,ratio,months,ci):
    orders=spaced(mask,24)
    full=orders&complete
    raw=ratio[full]
    pnl=raw*(1-.004)/(1+.004)-1
    k=int(np.ceil(.05*len(pnl)))
    ranked=np.sort(pnl)
    missing=int(orders.sum()-len(pnl))
    out=dict(orders=int(orders.sum()),complete=len(pnl),unresolved=missing,
             basePct=float(100*np.mean(raw*(1-.002)/(1+.002)-1)),stressPct=float(100*pnl.mean()),
             medianPct=float(100*np.median(pnl)),profitablePct=rate((pnl>0).sum(),len(pnl)),
             top5ContributionPP=float(100*ranked[-k:].sum()/len(pnl)),
             top5SharePct=rate(ranked[-k:].sum(),pnl.sum()),
             trimmedPct=float(100*ranked[:-k].mean()),
             missingLossPct=float(100*(pnl.sum()-missing)/orders.sum()))
    if ci:
        out["stressCIpct"]=block_ci(pnl,np.ones(len(pnl)),months[np.where(full)[0]])
    return out

def windows(op,hi,lo,cl,start,end,horizon):
    stop=end-horizon-1
    entry=op[start+2:stop+2]
    highest=forward(hi[start+2:end],horizon,np.maximum)
    lowest=forward(lo[start+2:end],horizon,np.minimum)
    return entry,highest,lowest,cl[start+1+horizon:end]/entry


def study(data,symbols):
    ok,features=flags(data)
    op,hi,lo,cl=np.moveaxis(data[:,:,:4],2,0)
    years={}
    for year,start,end in ((2024,OFFSET,OFFSET+366*24),(2025,OFFSET+366*24,T)):
        results={}
        # i = last fully observed bar, enter i+2 after a full hour of latency.
        for horizon,move in HORIZONS:
            stop=end-horizon-1
            base=slice(start,stop)
            entry,highest,lowest,ratio=windows(op,hi,lo,cl,start,end,horizon)
            complete=np.isfinite(highest)&np.isfinite(lowest)
            up=highest>=entry*(1+move)
            down=lowest<=entry*(1-move)
            months=np.array([datetime.fromtimestamp((h.START+(i-OFFSET+2)*h.HOUR)/1000,timezone.utc).month
                             for i in range(start,stop)])
            sub=ok[base]
            result=dict(eligible=int(sub.sum()),complete=int((sub&complete).sum()),
                        events=int((up&complete&sub).sum()),features={})
            for name,flag in zip(NAMES,features):
                main=name=="volume" and horizon==24
                item=compare(sub,flag[base],complete,up,down,months,main)
                if horizon==24:
                    item["trade"]=economics(sub&flag[base],complete,ratio,months,main)
                if main:
                    orders=spaced(sub&flag[base],24)
                    good=orders&complete
                    pnl=np.where(good,ratio*(.996/1.004)-1,0.)
                    result["bySymbol"]={symbol:dict(orders=int(orders[:,j].sum()),
                        complete=int(good[:,j].sum()),netSumPct=float(100*pnl[:,j].sum()),
                        signals=int((sub[:,j]&flag[base,j]).sum()),
                        hits=int((sub[:,j]&flag[base,j]&up[:,j]&complete[:,j]).sum()))
                        for j,symbol in enumerate(symbols)}
                result["features"][name]=item
            results[str(horizon)]=result
        years[str(year)]=results
    return years


def run():
    data,universe,digest=load()
    result=dict(universe=universe,hash=digest,count=data.shape[1],years=study(data,[k for k,v in universe.items() if v["status"]=="included"]))
    Path("docs/research/h20-results.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    with Path("docs/research/h20-summary.csv").open("w",newline="") as stream:
        import csv
        table=[]
        for year,items in result["years"].items():
            for n,item in items.items():
                for feature,z in item["features"].items():
                    row=dict(year=year,hours=n,feature=feature,**{k:v for k,v in z.items() if k not in ("trade","diffCIpp")})
                    row.update({k:v for k,v in z.get("trade",{}).items() if k not in ("stressCIpct","complete")})
                    table.append(row)
        w=csv.DictWriter(stream,fieldnames=list(dict.fromkeys(k for row in table for k in row)),lineterminator="\n")
        w.writeheader()
        w.writerows(table)
    print(result["count"],digest)


if __name__=="__main__":
    run()
