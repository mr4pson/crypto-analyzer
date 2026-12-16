"""Matched 80-day funding vs dated basis. No live trading."""
from h25_data import ASSETS, DATES, h, window, tasks
import sys
sys.path.insert(0,'tmp/h8-packages')
import numpy as np
from pathlib import Path
import csv
import json

REPORT = Path('docs/research')
H = h.HOUR


def load(s,k,start,end,months):
    data = {}
    for month in months:
        for r in h.rows(s,k,month):
            stamp = h.stamp(r[0])
            if not start <= stamp <= end:
                continue
            t = stamp//H*H
            assert t not in data, (s,k,stamp)
            if k=='funding':
                assert int(r[1])==8 and stamp-t<60000
                data[t] = float(r[2])
            else:
                assert t==stamp
                data[t] = tuple(float(r[i]) for i in [1,2,4,5])
    return data


def economics(s0,s1,f0,f1,funding,mult):
    spot_fee, short_fee = .0015*mult, .001*mult
    capital = s0*(1+spot_fee)+2*f0
    cost = spot_fee*(s0+s1)+short_fee*(f0+f1)
    basis = (f0-s0)-(f1-s1)
    net = 100*(basis+funding-cost)/capital
    return dict(capital=capital, basisPct=100*basis/capital, fundingPct=100*funding/capital,
                costsPct=100*cost/capital, netPct=net,
                excessPct=net-100*(1.03**(80/365)-1),
                vs5Pct=net-100*(1.05**(80/365)-1))


def repair(f,mark,ticks,months):
    from datetime import datetime, timezone
    from zipfile import ZipFile
    from io import TextIOWrapper
    gaps = set(ticks)-mark.keys()
    for day in sorted({datetime.fromtimestamp(t/1000,timezone.utc).strftime('%Y-%m-%d') for t in gaps}):
        key = h.key(f,'mark',day).replace('/monthly/','/daily/')
        dest = h.ROOT/'repair'
        dest.mkdir(exist_ok=True)
        h.cache(dest,key)
        count = 0
        with ZipFile(dest/Path(key).name) as z, z.open(z.namelist()[0]) as stream:
            for r in csv.reader(TextIOWrapper(stream,encoding='utf-8-sig')):
                if r[0]=='open_time':
                    continue
                t = h.stamp(r[0])
                if t in gaps:
                    assert t not in mark
                    mark[t] = tuple(float(r[i]) for i in [1,2,4,5])
                    count += 1
        fixes.append(dict(key=key,hours=count))


fixes = []


def evaluate(s,d,mode):
    start,end,ms = window(d)
    f = s if mode=='H25' else s+'_'+d
    spot = load(s,'spot',start,end,ms)
    trade = load(f,'perp',start,end,ms)
    mark = load(f,'mark',start,end,ms)
    rates = load(s,'funding',start,end,ms) if mode=='H25' else {}
    if mode=='H25':
        expected = set(range(start+4*H,end,8*H))
        assert len(expected)==240 and set(rates)==expected, (s,d,len(rates),expected^rates.keys())
    ticks = range(start,end,H)
    repair(f,mark,ticks,ms)
    assert all(t in mark for t in ticks), (f,d,'missing mark',set(ticks)-mark.keys())
    assert all(v[t][3]>0 for v in (spot,trade) for t in (start,end)), (f,d,'volume')
    s0,s1 = spot[start][0],spot[end][0]
    f0,f1 = trade[start][0],trade[end][0]
    flow = np.array([rates[t]*mark[t-H][2] if t in rates else 0 for t in ticks])
    high = np.array([mark[t][1] for t in ticks])
    rows = []
    for mult in [1,2]:
        # Count a debit immediately and delay a credit until after the intra-hour high.
        balance = 2*f0-.001*mult*f0+f0-high+flow.cumsum()-np.maximum(flow,0)
        buffer = min((balance/high).min(),(3*f0-f1+flow.sum()-.001*mult*(f0+f1))/f1)
        rows.append(dict(mode=mode,asset=s,expiry=d,mult=mult,spotIn=s0,spotOut=s1,
                         shortIn=f0,shortOut=f1,events=len(rates),funding=flow.sum(),
                         minMarginPct=100*buffer,**economics(s0,s1,f0,f1,flow.sum(),mult)))
    return rows


def summary(rows):
    idx = np.random.default_rng(2526).integers(0,len(DATES),(10000,len(DATES)))
    def ci(x):
        return [float(x.mean()), *np.percentile(x[idx].mean(1),[5,95])]
    out = {}
    for mult in (1,2):
        pairs = []
        for mode in ('H25','H26'):
            subset = [r for r in rows if r['mode']==mode and r['mult']==mult]
            def values(k):
                return np.array([r[k] for r in subset]).reshape(len(DATES),2)
            v = values('excessPct')
            x = v.mean(1)
            pairs.append(x)
            recent = x[11:]
            out[mode+'x'+str(mult)] = dict(
                meanNet=values('netPct').mean(), vs3=ci(x), vs5=values('vs5Pct').mean(),
                btc=v[:,0].mean(), eth=v[:,1].mean(), recent=recent.mean(),
                recentNet=values('netPct')[11:].mean(), recentWins=int(sum(recent>0)),
                wins=int(sum(x>0)), worst=x.min(), worstDate=DATES[x.argmin()],
                bestDate=DATES[x.argmax()], withoutBest=np.delete(x,x.argmax()).mean(),
                margin=values('minMarginPct').min(), funding=values('fundingPct').mean(),
                basis=values('basisPct').mean(), costs=values('costsPct').mean())
        out['difference'+str(mult)] = ci(pairs[1]-pairs[0])
    return out


if __name__=='__main__':
    rows,errors = [],[]
    for d in DATES:
        for s in ASSETS:
            for mode in ('H25','H26'):
                try:
                    rows.extend(evaluate(s,d,mode))
                except (AssertionError, KeyError, ValueError, OSError) as exc:
                    errors.append((d,s,mode,str(exc)[:135]))
    if errors:
        print(*errors,sep='\n')
        raise ValueError(len(errors))
    out = summary(rows)
    out['repairs'] = fixes
    out['archives'] = len(set(tasks()))
    (REPORT/'h25-h26-results.json').write_text(json.dumps(out,indent=2,allow_nan=False)+'\n')
    with (REPORT/'h25-h26-windows.csv').open('w',newline='') as fp:
        w = csv.DictWriter(fp,fieldnames=rows[0].keys())
        w.writeheader()
        w.writerows(rows)
