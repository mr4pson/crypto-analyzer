"""Post-hoc timing diagnostic. Same locked H23 signals, no rule changes."""
from h22_h23 import (np,ROOT,REPORT,WINDOWS,context,events,design,expit,outcome,spaced,
                     MONTH,months_ci,pnl,datetime,timezone,FIRST,h)
import json


def run():
    data=json.loads((REPORT/"h23-results.json").read_bytes())
    z=data["model"]
    price=np.load(ROOT/"panel.npy",mmap_mode="r")
    oi=np.load(ROOT/"oi.npy")
    ok,ret,m=context(price)
    raw,i,j,x=events(price,oi,ok,ret,m)
    selected=expit(design(x,np.array(z["mean"]),np.array(z["scale"]))@np.array(z["coefficients"]))>=z["threshold"]
    result={}
    for year,start,end in WINDOWS:
        stop=end-25
        gross=outcome(price,start,end,24)
        mask=np.zeros_like(gross,bool)
        keep=selected&(i>=start)&(i<stop)
        mask[i[keep]-start,j[keep]]=True
        t,a=np.where(spaced(mask,24)&np.isfinite(gross))
        p=pnl(gross[t,a])
        assert abs(100*p.mean()-data[year]["economics"]["stressPct"])<1e-8
        dates=np.array([datetime.fromtimestamp((FIRST+(start+int(k)+2)*h.HOUR)/1000,timezone.utc).date().isoformat() for k in t])
        days,counts=np.unique(dates,return_counts=True)
        peak=days[np.argmax(counts)]
        months=MONTH[t+start+2]
        row=dict(days=len(days),peakDay=peak,peakTrades=int(counts.max()),uniqueHours=len(set(t)),
                 monthly=[dict(month=int(n),count=int(sum(months==n)),meanPct=float(100*p[months==n].mean()))
                          for n in np.unique(months)])
        for label,group in [("sameHourOthers",ok[start:stop]&~mask),("sameHourOtherSurges",raw[start:stop]&~mask)]:
            avail=group&np.isfinite(gross)
            count=avail.sum(axis=1)
            mean=np.where(avail,pnl(gross),0.).sum(axis=1)/np.maximum(1,count)
            use=count[t]>0
            ref=mean[t[use]]
            diff=p[use]-ref
            row[label]=dict(matches=len(ref),meanSignal=100*p[use].mean(),meanControl=100*ref.mean(),
                            deltaPP=100*diff.mean(),ci=months_ci(diff,months[use],int(months.max())))
        result[year]=row
        print(year,row["days"],row["peakDay"],row["peakTrades"],row["sameHourOthers"],row["sameHourOtherSurges"])
    (REPORT/"h23-diagnostic.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")


if __name__=="__main__":
    run()
