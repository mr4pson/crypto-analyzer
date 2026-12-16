"""Two-sided OKX spot screen. All PnL is incremental to the starting inventory."""
from h27_data import ROOT, JOBS, DATES, api, Path, run_path, gzip, json
from concurrent.futures import ProcessPoolExecutor
from bisect import bisect_left, bisect_right
from zipfile import ZipFile
from io import TextIOWrapper
import csv
import sys
sys.path.insert(0,'tmp/h8-packages')
import numpy as np

h = run_path(str(Path(__file__).with_name('h3-okx.py')))
CASES = dict(base=(250,1), slow=(1000,1), double=(250,2), front=(250,0))
REPORT = Path('docs/research')


def tape(path,s,start):
    events = []
    ids = set()
    with ZipFile(path) as z, z.open(z.namelist()[0]) as raw:
        for r in csv.DictReader(TextIOWrapper(raw,encoding='utf-8-sig',newline='')):
            t = int(r['created_time'])
            if not start <= t < start+3600000 or r['source']!='0':
                continue
            key = int(r['trade_id'])
            assert key not in ids and r['instrument_name']==s and r['side'] in ('buy','sell')
            ids.add(key)
            px,qty = float(r['price']),float(r['size'])
            assert px>0 and qty>0
            events.append((t,key,1 if r['side']=='buy' else -1,px,qty))
    assert events
    return sorted(events)


def capture(path,s,start,points):
    book,gaps,bids,asks = {},[],{},{}
    latest = -1
    it = iter(sorted(points))
    point = next(it)
    with gzip.open(path) as stream:
        for line in stream:
            r = json.loads(line)
            t = int(r['ts'])
            assert r['instId']==s and t>=latest and r['action'] in ('snapshot','update')
            if latest<0:
                assert r['action']=='snapshot' and start<=t<start+1000
            elif t-latest>1000:
                gaps.append((latest,t))
            while point is not None and point<t:
                if point-latest<=1000 and bids and asks and max(bids)<min(asks):
                    book[point]=(sorted(bids.items(),reverse=True)[:400],sorted(asks.items())[:400])
                point = next(it,None)
            if r['action']=='snapshot':
                bids.clear()
                asks.clear()
            h['apply_levels'](bids,r['bids'])
            h['apply_levels'](asks,r['asks'])
            latest=t
    assert point is None and latest>=start+3600000
    return book,gaps


def cycle(decision,arrival,exit_book,trades,q):
    bid,ask = (side[0][0] for side in decision)
    mid = (bid+ask)/2
    amount = 1000/mid
    fills = []
    rejected = 0
    for i,side,price in [(0,1,bid),(1,-1,ask)]:
        if side*(price-arrival[1-i][0][0])>=0:
            fills.append(0.)
            rejected+=1
        else:
            queue = dict(arrival[i]).get(price,0)*q
            fills.append(h['passive_fill'](trades,side,price,amount,queue)[0])
    buy,sell = fills
    inventory = buy-sell
    cash = sell*ask-buy*bid
    passive = buy*bid+sell*ask
    mark = (exit_book[0][0][0]+exit_book[1][0][0])/2
    sweep,left = h['sweep'](exit_book[int(inventory<0)],abs(inventory))
    if left:
        return None
    gross = cash+(sweep if inventory>=0 else -sweep)
    fees = .0008*passive+.001*sweep
    return dict(spreadBp=(ask-bid)*10000/mid, rejected=rejected, buy=buy/amount,sell=sell/amount,
                maker=passive,taker=sweep,marked=cash+inventory*mark,gross=gross,
                net=gross-fees,stress=gross-2*fees)


def replay(job):
    s,d = job
    start = api['millis'](d)
    tape_path = ROOT/f'{s}-trades-{d}.zip'
    l2 = ROOT/f'{s}-{d}.gz'
    events = tape(tape_path,s,start)
    times = [r[0] for r in events]
    minutes = range(1,60)
    points = {start+m*60000+offset for m in minutes for delay,_ in CASES.values()
              for offset in (0,delay,30000+4*delay)}
    book,gaps = capture(l2,s,start,points)
    rows = []
    for m in minutes:
        t = start+m*60000
        for name,(delay,q) in CASES.items():
            a,_,c,e = h['timing'](t,delay,30000)
            row = dict(symbol=s,date=str(d),minute=m,case=name)
            if any(k not in book for k in (t,a,e)) or any(x<e and y>t for x,y in gaps):
                rows.append(dict(row,status='gap'))
                continue
            trades = events[bisect_right(times,a):bisect_left(times,c)]
            result = cycle(book[t],book[a],book[e],trades,q)
            rows.append(dict(row,status='valid',**result) if result else dict(row,status='depth'))
    return rows,dict(symbol=s,date=str(d),events=len(events),gaps=len(gaps),
                     tradeHash=h['file_digest'](tape_path),cachedL2Hash=h['file_digest'](l2))


def stats(rows):
    valid = [r for r in rows if r['status']=='valid']
    n = len(valid)
    out = dict(valid=n,gaps=sum(r['status']=='gap' for r in rows),depth=len(rows)-n-sum(r['status']=='gap' for r in rows))
    if not valid:
        return out
    def total(k):
        return sum(r[k] for r in valid)
    count = sum(r['maker']>0 for r in valid)
    two = sum(min(r['buy'],r['sell'])>0 for r in valid)
    day_n = np.array([sum(r['date']==str(d) for r in valid) for d in DATES])
    samples = np.random.default_rng(27).integers(0,7,(10000,7))
    def ci(k):
        sums = np.array([sum(r[k] for r in valid if r['date']==str(d)) for d in DATES])
        den = day_n[samples].sum(1)
        values = 10*sums[samples].sum(1)[den>0]/den[den>0]
        return [10*total(k)/n,*np.percentile(values,[5,95])]
    out.update(spreadBp=total('spreadBp')/n,rejected=total('rejected'),one=count-two,both=two,
               noFill=n-count,filledSides=sum((r['buy']>0)+(r['sell']>0) for r in valid),
               maker=total('maker'),taker=total('taker'),gross=total('gross'),net=total('net'),
               stress=total('stress'),marked=total('marked'),filledNetBp=10*total('net')/count if count else None,
               grossBp=ci('gross'),netBp=ci('net'),stressBp=ci('stress'))
    return out


if __name__=='__main__':
    with ProcessPoolExecutor(4) as pool:
        batches = list(pool.map(replay,JOBS))
    rows = [r for batch,_ in batches for r in batch]
    data = {s:{case:stats([r for r in rows if r['case']==case and r['symbol']==s])
               for case in CASES} for s in api['INSTRUMENTS']}
    data['data'] = [info for _,info in batches]
    (REPORT/'h27-results.json').write_text(json.dumps(data,indent=2,allow_nan=False)+'\n')
    with (REPORT/'h27-cycles.csv').open('w',newline='') as fp:
        w = csv.DictWriter(fp,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        w.writeheader()
        w.writerows(rows)
