"""Direct Bybit liquidation notifications vs matched spot declines. No orders."""
from h28_data import ROOT, DAYS, SYMS, key, Path, gzip
from datetime import datetime, timezone
from hashlib import sha256
from zipfile import ZipFile
from io import TextIOWrapper
import csv
import json
import sys
sys.path.insert(0,'tmp/h8-packages')
import numpy as np

REPORT = Path('docs/research')
MIN = 60000000
HASHES = {}


def start(d):
    return int(datetime(d.year,d.month,d.day,tzinfo=timezone.utc).timestamp())*1000000


def load_prices(d,s):
    p = ROOT/Path(key(d,s)).name
    digest = sha256(p.read_bytes()).hexdigest()
    assert digest == Path(str(p)+'.CHECKSUM').read_text().split()[0]
    HASHES[p.name] = digest
    with ZipFile(p) as z, z.open(z.namelist()[0]) as stream:
        r = np.array([(int(x[0]),float(x[1]),float(x[4])) for x in csv.reader(TextIOWrapper(stream))])
    assert np.array_equal(r[:,0],start(d)+np.arange(1440)*MIN),p
    assert np.isfinite(r).all() and (r[:,1:]>0).all()
    return r[:,1],r[:,2]


def notifications(d):
    p = ROOT/f'{d}.csv.gz'
    HASHES[p.name] = sha256(p.read_bytes()).hexdigest()
    base = start(d)
    amounts = {s:np.zeros((288,2)) for s in SYMS}
    stamps = {s:[set() for _ in range(288)] for s in SYMS}
    times,delays = [],[]
    with gzip.open(p,'rt') as f:
        for r in csv.DictReader(f):
            ts,local = int(r['timestamp']),int(r['local_timestamp'])
            assert r['exchange']=='bybit' and base<=local<base+1440*MIN,(d,local)
            times.append(local)
            s = r['symbol']
            if s not in amounts:
                continue
            delays.append((local-ts)/1000)
            k = (local-base)//(5*MIN)
            v = float(r['price'])*float(r['amount'])
            assert np.isfinite(v) and v>0 and r['side'] in ('buy','sell'),r
            side = int(r['side']=='buy')
            amounts[s][k,side] += v
            if not side:
                stamps[s][k].add(ts)
    gap = np.diff([base,*sorted(times),base+1440*MIN]).max()/1e6
    info = dict(day=str(d),allRows=len(times),selected=len(delays),maxSilenceSec=gap,
                delayMs=np.percentile(delays,[0,50,95,100]).tolist())
    return amounts,stamps,info,delays


def pnl(gross,fee=.003):
    return 100*((1+gross/100)*(1-fee)/(1+fee)-1)


def match(move,amounts,stamps):
    signals = []
    quiet = []
    for i,r in enumerate(move):
        if r>=0:
            continue
        sell,buy = amounts[i]
        if sell==0 and not stamps[i]:
            quiet.append(i)
        if sell>=10000 and sell>buy and len(stamps[i])>=3 and (not signals or i-signals[-1]>=6):
            signals.append(i)
    used = signals.copy()
    for i in signals:
        eligible = [j for j in quiet if abs(move[j]-move[i])<=.15 and all(abs(j-k)>=6 for k in used)]
        c = min(eligible,key=lambda j:(abs(move[j]-move[i]),abs(i-j),j),default=None)
        if c is not None:
            used.append(c)
        yield i,c


def events(d,s,op,close,amounts,stamps):
    # 5m bar begins at b, closes at b+5. First eligible entry b+6.
    b = np.arange(0,len(op)-36,5)
    move = 100*(close[b+4]/op[b]-1)
    gross = 100*(op[b+36]/op[b+6]-1)
    for i,c in match(move,amounts,stamps):
        row = dict(day=str(d),symbol=s,entryMinute=int(b[i]+6),sellUSDT=amounts[i,0],buyUSDT=amounts[i,1],
                   timestamps=len(stamps[i]),move=move[i],entry=op[b[i]+6],exit=op[b[i]+36],
                   gross=gross[i],net=pnl(gross[i],.0015),stress=pnl(gross[i]))
        if c is not None:
            row.update(controlMinute=int(b[c]+6),controlMove=move[c],controlGross=gross[c],
                       controlStress=pnl(gross[c]),delta=pnl(gross[i])-pnl(gross[c]))
        yield row


def summary(rows):
    idx = np.random.default_rng(28).integers(0,len(DAYS),(10000,len(DAYS)))
    def ci(group,k):
        totals = np.array([sum(r[k] for r in group if r['day']==str(d)) for d in DAYS])
        n = np.array([sum(r['day']==str(d) for r in group) for d in DAYS])
        den = n[idx].sum(1)
        means = totals[idx].sum(1)[den>0]/den[den>0]
        return [totals.sum()/n.sum(),*np.percentile(means,[5,95])]
    def simple(group):
        if not group:
            return dict(n=0)
        return dict(n=len(group),**{k:np.mean([r[k] for r in group]) for k in ['gross','net','stress']})
    pairs = [r for r in rows if 'delta' in r]
    daily = {str(d):simple([r for r in rows if r['day']==str(d)]) for d in DAYS}
    best = max(set(r['day'] for r in rows),key=lambda d:(sum(r['stress'] for r in rows if r['day']==d),d))
    x = sorted(r['stress'] for r in rows)
    top = int(np.ceil(.05*len(x)))
    return dict(n=len(rows),days=len(set(r['day'] for r in rows)),pairs=len(pairs),
                ci={k:ci(rows,k) for k in ['gross','net','stress']},
                positivePct={k:100*sum(r[k]>0 for r in rows)/len(rows) for k in ['gross','net','stress']},
                matched={k:ci(pairs,k) for k in ['move','controlMove','stress','controlStress','delta']} if pairs else {},
                bestDay=best,withoutBest=simple([r for r in rows if r['day']!=best]),
                topCount=top,topContributionPP=sum(x[-top:])/len(x),withoutTop=np.mean(x[:-top]),
                assets={s:simple([r for r in rows if r['symbol']==s]) for s in SYMS},daily=daily)


if __name__=='__main__':
    rows,info,delays = [],[],[]
    for d in DAYS:
        amounts,stamps,audit,delta = notifications(d)
        info.append(audit)
        delays.extend(delta)
        for s in SYMS:
            rows.extend(events(d,s,*load_prices(d,s),amounts[s],stamps[s]))
    result = summary(rows)
    result.update(data=info,delayMs=np.percentile(delays,[0,50,95,100]).tolist(),
                  allRows=sum(r['allRows'] for r in info),selected=len(delays),hashes=HASHES)
    (REPORT/'h28-results.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')
    with (REPORT/'h28-events.csv').open('w',newline='') as f:
        writer = csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)
