"""H13h.2. Cash-constrained replay. No brokerage integration."""
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from threading import Lock
from h13h import h, Reserve, openings, metrics, LEVELS, F
from h13a3 import TIMES, allocate, bars, run_case
import h13a3_data as source

RATE = .35
locks = [Lock() for _ in range(128)]
downloaded = set()


def quotes(code,day):
    path = source.CACHE/f'{code}_{day}.json'
    if not path.exists():
        with locks[hash(path)%len(locks)]:
            if not path.exists():
                if '--fetch' not in sys.argv:
                    raise RuntimeError(f'Missing {path}, use backtest:h13h2-data')
                source.bars((code,day))
                downloaded.add(path)
                if len(downloaded)%20==0:
                    print('Fetched',len(downloaded),flush=True)
    return bars(code,day)


def gross(q,u):
    return sum(abs(n)*u[c] for c,n in q.items())


def close_part(old,new):
    if old*new<=0:
        return -old
    return new-old if abs(new)<abs(old) else 0


def execute(pos,goal,unit,cash,fee,book):
    """Previous-close budget. Credits from reductions usable next bar."""
    pos = dict(pos)
    trades = []
    for tm in TIMES:
        remaining = cash-RATE*gross(pos,unit)
        for c,target in goal.items():
            bar = book.get(c,{}).get(tm)
            if not bar:
                continue
            op,cl,vol = bar
            assert op>0 and cl>0
            limit = math.floor(vol/10)
            old = pos.get(c,0)
            cut = close_part(old,target)
            n = max(-limit,min(limit,cut))
            add = 0
            if n==cut:
                room = max(0,math.floor((remaining-abs(n)*unit[c]*fee)/((RATE+fee)*unit[c])))
                size = min(limit-abs(n),room)
                add = max(-size,min(size,target-old-n))
            amount = n+add
            if amount:
                bill = abs(amount)*unit[c]*fee
                remaining -= bill+RATE*abs(add)*unit[c]
                cash -= bill
                pos[c] = old+amount
                trades.append((c,amount,(op+cl)/2))
    return {c:n for c,n in pos.items() if n},trades


def limit_goal(pos,goal,unit,cash,fee):
    bill = sum(abs(goal.get(c,0)-pos.get(c,0))*unit[c] for c in unit)*fee
    need = RATE*gross(goal,unit)
    if need+bill<=cash or not need:
        return goal,0.
    k = max(0.,cash-bill)/need
    return {c:int(n*k) for c,n in goal.items()},need+bill-cash


def sell_extra(fund,day,amount):
    price = fund.quotes.get(day)
    if amount>0 and price and fund.qty:
        fund.sell(min(fund.qty,math.ceil(amount/(price*(1-F)))),price)


def replay(data,weights,cap,fee,tax,fund,retry,signals):
    dates,daily,rows,_,_,prices = data
    nav = cash = cap
    fees = taxes = gain = prev = 0.
    pos,old,wait = {},{},{}
    hist,events = [],[]
    forced = 0
    @lru_cache(None)
    def mark(c,j):
        row = rows[c].get(dates[j])
        if not h.a.is_valid_bar(row):
            raise ValueError((c,dates[j]))
        return float(row['CLOSE']),h.a.row_multiplier(row)

    for j,sched in enumerate(daily):
        day = dates[j+1]
        w = weights.get(j)
        settled = fund.pending if fund.quotes.get(day) else 0.
        cash = fund.begin(j,day,cash,nav,prev,w)
        if w is None and cash<RATE*prev:
            sell_extra(fund,day,.15*nav+.30*prev-cash-fund.pending)
        codes = sorted(set(pos).union(*(sched.values())))
        unit = {c:math.prod(mark(c,j)) for c in codes}
        goal = dict.fromkeys(codes,0)
        if w is not None:
            wait = {}
        attempted = cancelled = 0
        for s,legs in sched.items():
            prior = old.get(s,[])
            current = sum(pos.get(c,0)*unit[c] for c in prior if c in pos)
            target = None
            if w is not None:
                target = nav*w.get(s,0)
            elif retry and s in wait and not fund.pending:
                desired = wait.pop(s)
                if desired*signals[j,s]>0:
                    attempted += 1
                    target = desired
                else:
                    cancelled += 1
            if target is None and prior!=legs:
                target = current
            if target is None:
                goal.update({c:pos.get(c,0) for c in legs})
            else:
                goal.update(zip(legs,allocate(target,[unit[c] for c in legs])))
        limited,gap = limit_goal(pos,goal,unit,cash,fee)
        if gap:
            sell_extra(fund,day,gap-fund.pending)
        changed = [c for c in codes if limited[c]!=pos.get(c,0)]
        book = {c:quotes(c,day) for c in changed}
        opening = cash
        before = pos
        pos,trades = execute(pos,limited,unit,cash,fee,book) if changed else (dict(pos),[])
        active = {c for legs in sched.values() for c in legs}
        for c in set(pos)-active:
            forced += 1
            trades.append((c,-pos.pop(c),mark(c,j+1)[0]))
        short = 0
        for s,legs in sched.items():
            if any(goal[c]!=pos.get(c,0) for c in legs):
                short += 1
                if retry and s not in wait:
                    wait[s] = sum(goal[c]*unit[c] for c in legs)
        pnl = sum(n*(mark(c,j+1)[0]-mark(c,j)[0])*mark(c,j+1)[1] for c,n in before.items())
        for c,n,px in trades:
            close,m = mark(c,j+1)
            cost = abs(n)*px*m*fee
            fees += cost
            pnl += n*(close-px)*m-cost
        prev = sum(abs(n)*math.prod(mark(c,j+1)) for c,n in pos.items())
        last = j==len(daily)-1
        if last:
            pnl -= prev*fee
            fees += prev*fee
        cash += pnl
        gain += pnl
        if last or dates[j+2][:4]!=day[:4]:
            levy = tax*max(0.,gain)
            cash -= levy
            taxes += levy
            gain = 0.
        nav = cash+fund.finish(cash,prices[j],last)
        assert nav>0
        hist.append((day,nav,cash,prev))
        events.append((opening,settled,fund.pending,gap,short,attempted,cancelled,len(trades)))
        old = sched
    return hist,events,forced,fees,taxes

def run():
    data,_ = h.prepare()
    raw = h.inputs()
    wf = h.weekly_factory(raw,data)
    plans = h.read(h.OUT/'h13d-results.json')['plans']
    weights = {m:wf(plans[k],m=='A')[0] for m,k in [('A','positive12'),('B','pnl12')]}
    sig = {(j,s):h.a.compute_signal_and_vol(*v,raw[-1]+j-1,20)[0]
           for j in range(len(data[1])) for s,v in raw[4].items()}
    prices = openings()
    with (h.OUT/'h13h.csv').open() as f:
        refs = {(r['model'],int(r['cap']),int(r['bps']),float(r['tax']),r['mode']):r
                for r in h.csv.DictReader(f)}
    dates = data[0][1:]
    years = (h.date.fromisoformat(dates[-1])-h.date.fromisoformat(dates[0])).days/365
    ci = h.bootstrap(dates)

    def case(key):
        model,cap,bps,tax = key
        w = weights[model]
        fee = bps/10000
        out,ledger = [],[]
        for mode in ('50','dyn'):
            ctrl = run_case((*data[:3],w,*data[4:]),cap,True,3,fee=fee,tax=tax,
                            quick=True,reserve=Reserve(mode,tax,prices))
            assert abs(ctrl[0][-1][1]-float(refs[key+(mode,)]['end']))<.01
            if mode=='50':
                br = h.np.array(h.changes([x[1] for x in ctrl[0]],cap))
        ref = refs[key+('50',)]
        dyn = refs[key+('dyn',)]
        for retry in (False,True):
            fund = Reserve('dyn',tax,prices)
            hist,events,forced,fees,taxes = replay(data,w,cap,fee,tax,fund,retry,sig)
            vals = [r[1] for r in hist]
            m = metrics(cap,years,vals)
            ret = h.np.array(h.changes(vals,cap))
            avg,lo,hi = ci(ret-br)
            for level in LEVELS:
                gaps = [cash-level/100*g for _,v,cash,g in hist]
                m['days'+str(level)] = sum(x<0 for x in gaps)
                m['gap'+str(level)] = max(0.,-min(gaps))
            passed = (m['days35']==0 and not forced and lo>0 and m['dd']<=float(ref['dd'])
                      and m['cagr']>float(ref['cagr']))
            info = dict(model=model,cap=cap,bps=bps,tax=tax,mode='retry' if retry else 'wait')
            out.append(dict(**info,**m,base=float(ref['cagr']),dyn=float(dyn['cagr']),
                            baseDD=float(ref['dd']),change=m['end']-float(ref['end']),
                            avg=avg,lo=lo,hi=hi,limitedDays=sum(e[3]>0 for e in events),
                            incomplete=sum(e[4] for e in events),attempts=sum(e[5] for e in events),
                            cancelled=sum(e[6] for e in events),forced=forced,futuresFees=fees,
                            futuresTax=taxes,fundFees=fund.cost,fundTax=fund.levy,passed=passed))
            for (day,v,c,g),event in zip(hist,events):
                ledger.append([*info.values(),day,*[round(x,2) for x in (v,c,g,c-RATE*g,*event)]])
        return out,ledger

    jobs = [(m,c,b,t) for m in weights for c in h.CAPS for b in (6,12) for t in (0,.13)]
    with ThreadPoolExecutor(6) as pool:
        results = list(pool.map(case,jobs))
    with (h.OUT/'h13h2.csv').open('w',newline='') as f:
        writer = h.csv.DictWriter(f,fieldnames=results[0][0][0].keys())
        writer.writeheader()
        for rows,_ in results:
            writer.writerows(rows)
    with (h.OUT/'h13h2-daily.csv').open('w',newline='') as f:
        writer = h.csv.writer(f)
        writer.writerow(['model','cap','bps','tax','mode','day','nav','cash','gross','buffer35',
                         'availableOpen','settled','pending','plannedGap','incomplete','attempts','cancelled','fills'])
        for _,ledger in results:
            writer.writerows(ledger)
    print('Cases',len(jobs)*2,'new candles files',len(downloaded))


if __name__=='__main__':
    run()
