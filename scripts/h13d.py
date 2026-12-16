"""H13d. Retrospective selection, no live trading. Run via backtest:h13d."""
import sys
import random
from datetime import date
from statistics import mean, stdev
from functools import lru_cache
from bisect import bisect_left
from h13a3 import a, read, inputs, prepare, run_case, OUT, json, csv, changes
sys.path.insert(0,"tmp/h8-packages")
import numpy as np

CPI = 1.0952*1.0559*1.0692
CAPS = (250000,500000)
MAIN = "pnl12"
TAX = .13


def scores(raw,month):
    days,rate,rf,front,sig,_ = raw
    start = str(int(month[:4])-1)+month[4:]
    left = bisect_left(days,start)
    right = bisect_left(days,month)-1
    assert start<=days[left] and days[right][:7]<month
    monthly = {}
    x = a.simulate_portfolio(days,rate,rf,front,sig,left,right,6,"cta",20,.2,monthly_pnl=monthly)
    assert len(monthly)==12
    result = {}
    for s in front:
        cumul = [0]+[v[s] for v in monthly.values()]
        diffs = [b-a0 for a0,b in zip(cumul,cumul[1:])]
        assert abs(sum(diffs)-x["metrics"]["assetNetPnlRub"][s])<.01
        result[s] = dict(pnl=cumul[-1],stable=sum(v>0 for v in diffs),
                         ratio=mean(diffs)/stdev(diffs) if stdev(diffs)>0 else 0)
    return result


def pick(values,metric):
    order = sorted((s for s in values if values[s]["pnl"]>0),
                   key=lambda s:(-values[s].get(metric,0),-values[s]["pnl"],s))
    return order if metric=="positive" else order[:3]


def plan(months,ranking,metric,period):
    out = {}
    for m in months:
        if (int(m[5:])-1)%period==0:
            current = pick(ranking[m],metric)
        out[m] = current
    return out


def weekly_factory(raw,data):
    days,_,_,front,sig,first = raw
    weeks = data[3]
    names = list(front)
    state = {}
    for j,w in weeks.items():
        t = first+j
        assert data[0][j+1]==days[t]
        sv = {s:a.compute_signal_and_vol(*sig[s],t-1,20) for s in names}
        history = np.array([sig[s][0][t-60:t] for s in names],dtype=float)
        assert np.isfinite(history).all()
        state[j] = sv,np.cov(history)

    @lru_cache(None)
    def target(j,picks,adjust):
        sv,cov = state[j]
        def risk(w):
            v = np.array([w.get(s,0) for s in names])
            return float(np.sqrt(v@cov@v))
        w = a.compute_target_notionals(1.,{s:sv[s][0] for s in picks},{s:sv[s][1] for s in picks},.20)
        if not w:
            return {},0.
        base = risk(weeks[j])
        if adjust:
            k = min(base/risk(w),.5/max(map(abs,w.values())),2/sum(map(abs,w.values())))
            w = {s:v*k for s,v in w.items()}
        return w,risk(w)/base

    def weights(p,adjust):
        result,relative = {},[]
        for j in weeks:
            result[j],ratio = target(j,tuple(sorted(p[data[0][j+1][:7]])),adjust)
            relative.append(ratio)
        return result,mean(relative)
    return weights


def simulate(data,weights,cap,bps,tax=TAX):
    d,s,r,_,op,prices = data
    history,cov,forced,missing,fees,levy,log = run_case((d,s,r,weights,op,prices),cap,True,3,
                                                        fee=bps/10000,tax=tax,quick=True)
    assert not missing
    vals = [row[1] for row in history]
    fund = [row[-1] for row in history]
    returns = np.array(changes(vals,cap))
    ctrl = np.array(changes(fund,cap))
    years = (date.fromisoformat(d[-1])-date.fromisoformat(d[1])).days/365
    def annual(end,real=True):
        return 100*((end/cap/(CPI if real else 1))**(1/years)-1)
    covers = {s:100*mean(x for _,x in v) for s,v in cov.items() if v}
    all_signals = [x for v in cov.values() for _,x in v]
    actual = 100*mean(all_signals) if all_signals else 0
    worst = min(covers.values(),default=0)
    shortage = sum(cash<.2*g for _,v,cash,g,f in history)
    ok = not forced and not shortage and actual>=95 and worst>=90
    path = np.array([cap]+vals)
    return dict(end=vals[-1],total=100*(vals[-1]/cap-1),nominal=annual(vals[-1],False),
                real=annual(vals[-1]),fundReal=annual(fund[-1]),fees=fees,futuresTax=levy,
                dd=100*(1-path/np.maximum.accumulate(path)).max(),
                vol=returns.std(ddof=1)*np.sqrt(252)*100,coverage=actual,worst=worst,
                forced=len(forced),shortage=shortage,operational=ok,misses=sum(r[5]!=0 for r in log)),returns,ctrl


def bootstrap(days):
    months = np.unique([d[:7] for d in days],return_inverse=True)[1]
    n = np.bincount(months)
    w = np.random.default_rng(130).multinomial(len(n),np.ones(len(n))/len(n),10000)
    denom = w@n
    def ci(diff):
        means = (w@np.bincount(months,weights=diff))/denom
        return [float(10000*diff.mean()),*np.percentile(10000*means,[5,95]).tolist()]
    return ci

def run():
    data,_ = prepare()
    raw = inputs()
    days = data[0][1:]
    months = sorted(set(d[:7] for d in days))
    names = sorted(raw[3])
    ci = bootstrap(days)
    ranks = {m:scores(raw,m) for m in months}
    plans = {metric+str(p):plan(months,ranks,metric,p)
             for metric in ('pnl','stable','ratio') for p in (1,3,6,12)}
    plans['positive12'] = plan(months,ranks,'positive',12)
    assert [set(plans[MAIN][f'{y}-01']) for y in (2024,2025,2026)]==[
        {'MIX','Si','CNY'},{'CNY','Si','MIX'},{'CNY','GOLD','SILV'}]
    weights = weekly_factory(raw,data)
    old = read(OUT/'h13a3-results.json')['cases']
    rows,randoms,paths = [],[],{}
    for cap in CAPS:
        check = simulate(data,data[3],cap,6,0)[0]
        ref = next(x for x in old if x['cap']==cap and x['mini'] and x['bars']==3)
        assert abs(check['total']-ref['total'])<.0001
        for bps in (6,12):
            base,br,ctrl = simulate(data,data[3],cap,bps)
            def record(label,r,returns,rel):
                rows.append(dict(cap=cap,bps=bps,rule=label,forecastRatio=rel,**r,
                                 vsAll=ci(returns-br),vsFund=ci(returns-ctrl)))
                if label in ('all',MAIN,'pnl12_raw'):
                    paths[f'{cap}_{bps}_{label}'] = cap*np.cumprod(1+returns)
            record('all',base,br,1.)
            paths[f'{cap}_{bps}_fund'] = cap*np.cumprod(1+ctrl)
            for label,p in plans.items():
                for adjust in (True,False):
                    w,rel = weights(p,adjust)
                    r,ret,_ = simulate(data,w,cap,bps)
                    record(label+('' if adjust else '_raw'),r,ret,rel)
            main = next(r for r in rows if r['cap']==cap and r['bps']==bps and r['rule']==MAIN)
            sample = []
            for seed in range(1300,1500):
                rng = random.Random(seed)
                picks = {y:rng.sample(names,3) for y in ('2024','2025','2026')}
                w,_ = weights({m:picks[m[:4]] for m in months},True)
                r,_,_ = simulate(data,w,cap,bps)
                sample.append(r['real'])
                randoms.append(dict(cap=cap,bps=bps,seed=seed,real=r['real'],operational=r['operational']))
            main.update(p95=np.percentile(sample,95),median=np.median(sample),
                        asGood=sum(v>=main['real'] for v in sample))
            main['pass'] = bool(main['operational'] and main['vsAll'][1]>0 and main['vsFund'][1]>0
                                and main['real']>main['p95'])
            print(cap,bps,main['real'],main['p95'],flush=True)
    (OUT/'h13d-results.json').write_text(json.dumps(dict(rows=rows,plans=plans,ranks=ranks),
                                                  indent=2,allow_nan=False)+'\n')
    for label,table in [('random',randoms),('summary',rows)]:
        with (OUT/f'h13d-{label}.csv').open('w',newline='') as f:
            w = csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in table for k in row)))
            w.writeheader()
            w.writerows(table)
    with (OUT/'h13d-daily.csv').open('w',newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['date',*paths])
        writer.writerows(zip(days,*[v.round(2) for v in paths.values()]))


if __name__=='__main__':
    run()
