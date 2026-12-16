"""H13e-g. Retrospective comparisons only, no submission of orders."""
import math
from statistics import stdev
import h13d as h
from h13a3 import run_case

np = h.np
RULES = ('base','E05','E10','E15','E20','Fvote','Fsign','Ger','Glog','Gadx','Gvol')


def holds(targets, current, band):
    # Check gross before lot rounding, evaluating all proposed holds together.
    keep = {s for s,v in current.items() if abs(v)<=.5 and v*targets.get(s,0)>0
            and abs(v-targets[s])<=band*abs(targets[s])+1e-12}
    gross = sum(abs(current[s] if s in keep else v) for s,v in targets.items())
    return keep if gross<=2+1e-12 else set()


def adx(bars, n=14):
    tr = plus = minus = 0.
    dx = []
    level = None
    for step,((ph,pl,pc),(hi,lo,_)) in enumerate(zip(bars,bars[1:]),1):
        up,down = hi-ph,pl-lo
        k = 1 if step<=n else (n-1)/n
        tr = tr*k+max(hi-lo,abs(hi-pc),abs(lo-pc))
        plus = plus*k+(up if up>down and up>0 else 0)
        minus = minus*k+(down if down>up and down>0 else 0)
        if step<n:
            continue
        p,m = (plus/tr,minus/tr) if tr else (0,0)
        value = 100*abs(p-m)/(p+m) if p+m else 0.
        dx.append(value)
        if len(dx)==n:
            level = sum(dx)/n
        elif len(dx)>n:
            level = (level*(n-1)+value)/n
    assert level is not None
    return level


def features(logs, simple, bars):
    assert len(logs)>=120
    votes = sum(int(np.sign(sum(logs[-n:]))) for n in (5,10,20,60,120))
    prices = np.array([b[2] for b in bars[-21:]])
    path = sum(abs(np.diff(prices)))
    dist = sum(abs(v) for v in logs[-20:])
    return dict(Fvote=votes/5,Fsign=int(np.sign(votes)),
                Ger=bool(path and abs(prices[-1]-prices[0])/path>=.20),
                Glog=bool(dist and abs(sum(logs[-20:]))/dist>=.20),
                Gadx=adx(bars)>=20,Gvol=stdev(simple[-20:])>=.75*stdev(simple[-60:]))


def states(raw,weeks):
    days,_,_,front,sig,i = raw
    out = {j:{} for j in weeks}
    for s,sched in front.items():
        logs,simple,bars = [],[],[]
        close = 1.
        for t,day in enumerate(days):
            if t-i in weeks:
                out[t-i][s] = features(logs,simple,bars)
            if sig[s][1][t] is None:
                continue
            row = (sched[t-1] or sched[t])['by_date'][day]
            close *= math.exp(sig[s][1][t])
            factor = close/float(row['CLOSE'])
            high,low = float(row['HIGH'])*factor,float(row['LOW'])*factor
            assert high>=close-1e-8 and low<=close+1e-8 and low>0,(s,day)
            bars.append((high,low,close))
            logs.append(sig[s][1][t])
            simple.append(sig[s][0][t])
    return out


def modify(w,info,rule):
    if rule.startswith('F'):
        return {s:abs(v)*info[s][rule] for s,v in w.items()}
    return {s:v if info[s][rule] else 0 for s,v in w.items()}


def simulate(data,weights,cap,bps,tax,rule):
    d,s,r,_,op,prices = data
    band = int(rule[1:])/100 if rule.startswith('E') else 0.
    def policy(w,current):
        return holds(w,current,band)
    hist,cov,forced,missing,fees,levy,log = run_case(
        (d,s,r,weights,op,prices),cap,True,3,fee=bps/10000,tax=tax,
        quick=True,hold_policy=policy if band else None)
    assert not missing
    vals = [row[1] for row in hist]
    ret = np.array(h.changes(vals,cap))
    ctrl = np.array(h.changes([row[-1] for row in hist],cap))
    years = (h.date.fromisoformat(d[-1])-h.date.fromisoformat(d[1])).days/365
    path = np.array([cap]+vals)
    signals = [v for rows in cov.values() for _,v in rows]
    metrics = dict(end=vals[-1],cagr=100*((vals[-1]/cap)**(1/years)-1),
                   dd=100*(1-min(path/np.maximum.accumulate(path))),
                   vol=100*ret.std(ddof=1)*math.sqrt(252),fees=fees,orders=len(log),
                   partial=sum(x[5]!=0 for x in log),forced=len(forced),
                   shortage=sum(cash<.2*g for _,v,cash,g,f in hist),
                   count=len(signals),coverage=100*sum(signals)/len(signals),
                   worst=min(100*sum(v for _,v in group)/len(group)
                             for group in cov.values() if group))
    return metrics,ret,ctrl

def run():
    data,_ = h.prepare()
    raw = h.inputs()
    info = states(raw,data[3])
    factory = h.weekly_factory(raw,data)
    old = h.read(h.OUT/'h13d-results.json')
    ci = h.bootstrap(data[0][1:])
    rows = []
    for model,label in [('A','positive12'),('B','pnl12_raw')]:
        base,_ = factory(old['plans'][label.split('_')[0]],model=='A')
        variants = {k:base if k=='base' or k.startswith('E') else
                    {j:modify(w,info[j],k) for j,w in base.items()} for k in RULES}
        for cap in h.CAPS:
            for cost in (6,12):
                for tax in (0,.13):
                    ref,br,ctrl = simulate(data,base,cap,cost,tax,'base')
                    if tax:
                        saved = next(x for x in old['rows'] if x['rule']==label and
                                     x['cap']==cap and x['bps']==cost)
                        assert abs(ref['end']-saved['end'])<.01
                    for k,w in variants.items():
                        m,r,_ = simulate(data,w,cap,cost,tax,k)
                        avg,lo,hi = ci(r-br)
                        scale = (br-ctrl).std()/(r-ctrl).std()
                        equal = 1e4*((r-ctrl)*scale-(br-ctrl)).mean()
                        ok = (m['cagr']>ref['cagr'] and m['dd']<=ref['dd'] and lo>0
                              and equal>0 and (not k.startswith('E') or m['fees']<ref['fees']))
                        rows.append(dict(model=model,cap=cap,bps=cost,tax=tax,rule=k,**m,
                                         saved=ref['fees']-m['fees'],delta=m['cagr']-ref['cagr'],
                                         avg=avg,lo=lo,hi=hi,scale=scale,equal=equal,passed=bool(ok)))
    with (h.OUT/'h13efg.csv').open('w',newline='') as f:
        writer = h.csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(len(rows),'cases')


if __name__=='__main__':
    run()
