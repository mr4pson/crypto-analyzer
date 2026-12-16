"""H13a.3 historical lot and participation constraints, no orders."""
from h13a3_data import CACHE,MINI,small,inputs,read,a,json
from h13a2 import fund_data,fund,changes,OUT,csv
from math import floor, prod
from functools import lru_cache
from statistics import mean

FEE = .0006
TIMES = ('10:10','10:20','10:30')


def allocate(target,units):
    if len(units)==1:
        return [round(target/units[0])]
    assert 0<units[1]<units[0], units
    main = int(target/units[0])
    return [main,round((target-main*units[0])/units[1])]


@lru_cache(None)
def bars(code,d):
    return read(CACHE/f'{code}_{d}.json')


def fill(delta,quotes,count):
    left = abs(delta)
    signed = 1 if delta>0 else -1
    fills = []
    for tm in TIMES[:count]:
        if not left:
            break
        if tm in quotes:
            op,cl,vol = quotes[tm]
            n = min(left,floor(vol/10))
            if n>0:
                assert op>0 and cl>0
                fills.append((signed*n,(op+cl)/2))
                left -= n
    return fills,left*signed


def prepare():
    data = inputs()
    days,_,_,front,sig,i = data
    daily = read(CACHE/'schedule.json')
    assert len(daily)==len(days)-i
    rows = {c['secid']:c['by_date'] for f in front.values() for c in f[i:] if c}
    meta = {}
    for s in MINI:
        codes = sorted({small(s,c['secid']) for c in front[s][i:]})
        for code in codes:
            rows[code] = read(CACHE/f'{code}.json')
        enabled = [days[i+j] for j,r in enumerate(daily) if len(r[s])>1]
        dates = [d for code in codes for d,r in rows[code].items() if a.is_valid_bar(r) and d>=days[i]]
        meta[s] = dict(series=MINI[s][1],firstBar=min(dates),firstUsed=enabled[0],days=len(enabled))
    op,prices,info = fund_data(days[i:])
    weekly = {}
    for t in range(i,len(days)):
        if a.is_new_week(days,t,i):
            sv = {s:a.compute_signal_and_vol(*sig[s],t-1,20) for s in front}
            weekly[t-i] = a.compute_target_notionals(1.,{s:x[0] for s,x in sv.items()},
                                                      {s:x[1] for s,x in sv.items()},.20)
    return (days[i-1:],daily,rows,weekly,op,prices),meta


def run_case(data,cap,mini,count,*,fee=FEE,tax=0.,quick=False,hold_policy=None,reserve=None):
    year_gain = taxes = 0.
    dates,daily,rows,weekly,op,prices = data
    spent,units = fund(cap,.5 if reserve is None else 0.,op,prices,tax)
    cost0,passive = fund(cap,1,op,prices,tax)
    control = [cap-cost0+y for y in passive]
    cash,nav = cap-spent,cap
    missing,forced,log,history,errors,fees = [],[],[],[],[],0.
    pos,by_asset = {},{}
    coverage = {s:[] for s in daily[0]}
    full = 0

    @lru_cache(None)
    def mark(code,j):
        r = rows[code].get(dates[j])
        if a.is_valid_bar(r):
            return float(r['CLOSE']),a.row_multiplier(r)
        missing.append((code,dates[j]))
        assert j>0
        return mark(code,j-1)

    for j,sched in enumerate(daily):
        d = dates[j+1]
        reb = j in weekly
        if reserve is not None:
            cash = reserve.begin(j,d,cash,nav,history[-1][3] if history else 0.,weekly.get(j))
        held = set()
        if reb and hold_policy:
            current = {}
            for name,legs0 in sched.items():
                codes = legs0 if mini else legs0[:1]
                if codes==by_asset.get(name):
                    current[name] = sum(pos.get(c,0)*prod(mark(c,j)) for c in codes)/nav
            held = hold_policy(weekly[j],current)
        gross = gap = err = 0.
        complete = True
        for s,legs in sched.items():
            active = legs if mini else legs[:1]
            old = by_asset.get(s,[])
            action = (reb and s not in held) or old!=active
            def size(code):
                px,m = mark(code,j)
                return px*m
            if action or reb:
                target = nav*weekly[j].get(s,0) if reb else sum(pos.get(c,0)*size(c) for c in old)
                orders = dict(zip(active,allocate(target,[size(c) for c in active])))
            for code in dict.fromkeys(old+active):
                qty = pos.get(code,0)
                close,m = mark(code,j+1)
                if qty:
                    gap += qty*(close-mark(code,j)[0])*m
                if action:
                    delta = orders.get(code,0)-qty
                    if delta:
                        filled,left = fill(delta,bars(code,d),count)
                        emergency = code not in active and left!=0
                        log.append((d,s,code,delta,delta-left,left,int(emergency)))
                        if emergency:
                            forced.append([d,code,left])
                            assert a.is_valid_bar(rows[code].get(d)),(code,d)
                            filled.append((left,close))
                        for n,px in filled:
                            charge = abs(n)*px*m*fee
                            fees += charge
                            gap += n*(close-px)*m-charge
                            qty += n
                if code not in active:
                    assert not qty
                pos[code] = qty
                gross += abs(qty)*close*m
            if reb:
                actual = sum(pos[c]*size(c) for c in active)
                err += abs(actual-target)/nav
                if target:
                    coverage[s].append((d,actual*target>0))
                    complete &= actual*target>0
                else:
                    complete = False
            by_asset[s] = active
        if reb:
            errors.append(100*err)
            full += complete
        cash += gap
        year_gain += gap
        if j==len(daily)-1:
            cash -= gross*fee
            fees += gross*fee
            year_gain -= gross*fee
        if j==len(daily)-1 or dates[j+2][:4]!=d[:4]:
            levy = tax*max(0.,year_gain)
            taxes += levy
            cash -= levy
            year_gain = 0.
        nav = cash+(units[j] if reserve is None else reserve.finish(cash,prices[j],j==len(daily)-1))
        assert nav>0
        history.append((d,nav,cash,gross,control[j]))
    if quick:
        return history,coverage,forced,missing,fees,taxes,log
    vals = [r[1] for r in history]
    ret,base = changes(vals,cap),changes(control,cap)
    m = a.compute_performance_metrics(dates[1:],vals,ret,base,cap)
    ci = a.block_bootstrap_ci(dates[1:],[r-f for r,f in zip(ret,base)])
    cov = {s:100*mean(x for _,x in v) for s,v in coverage.items()}
    all_obs = [v for group in coverage.values() for v in group]
    shortage = {k:sum(c<g*k/100 for d,v,c,g,z in history) for k in (20,30,40)}
    overall = 100*mean(x for d,x in all_obs)
    recent = [x for d,x in all_obs if d>="2026-09-15"]
    return dict(recentSignals=len(recent),recentCoverage=100*mean(recent),cap=cap,mini=mini,bars=count,coverage=overall,byAsset=cov,
        fullWeeks=full,weeks=len(errors),absWeightErrorPP=mean(errors),missing=missing,
        forced=forced,orders=len(log),partialOrMissed=sum(r[5]!=0 for r in log),
        missed=sum(r[4]==0 for r in log),shortage=shortage,fees=fees,
        total=m['totalReturnPct'],vsFund=m['excessReturnPct'],drawdown=m['maxDrawdownPct'],
        ci=ci,operational=overall>=95 and min(cov.values())>=90 and not shortage[20] and not forced and not missing),log,history


def run():
    data,meta = prepare()
    # Separate post-hoc check, start again with original ruble balances.
    dates,daily,rows,weekly,_,_ = data
    offset = next(j for j in weekly if dates[j+1]>='2026-09-15')
    block = read(CACHE.parent/'h13'/'LQDT_tqbr_h13a2.json')
    index = block['columns'].index
    prices = {r[index('TRADEDATE')]:r for r in block['data']}
    op = prices[dates[offset+1]][index('OPEN')]
    px = [prices[d][index('CLOSE')] for d in dates[offset+1:]]
    fresh = (dates[offset:],daily[offset:],rows,{j-offset:w for j,w in weekly.items() if j>=offset},op,px)
    restart = [run_case(fresh,c,True,3)[0] for c in (100000,250000,500000,1000000)]
    records = []
    with (OUT/'h13a3-orders.csv').open('w',newline='') as f, (OUT/'h13a3-daily.csv').open('w',newline='') as g:
        w,v = csv.writer(f),csv.writer(g)
        w.writerow(['capital','mini','bars','date','asset','code','wanted','filled','residual','forced'])
        v.writerow(['capital','mini','bars','date','nav','cash','gross','passive'])
        for cap in (100000,250000,500000,1000000):
            for mini in (False,True):
                for count in (1,3):
                    r,log,history = run_case(data,cap,mini,count)
                    records.append(r)
                    w.writerows((cap,mini,count,*x) for x in log)
                    v.writerows((cap,mini,count,*x) for x in history)
    (OUT/'h13a3-results.json').write_text(json.dumps(dict(contracts=meta,cases=records,restartDate=dates[offset+1],restart=restart),indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    run()
