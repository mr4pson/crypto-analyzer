"""H13a.2. Fixed nominal sizes, fixed fund allocation, no broker connection."""
import csv
import json
from hashlib import sha256
from math import floor
from h13a_review import a, ROOT, OLD, OUT, inputs, read
from h13_data import fetch_paginated_history

SIZES = (100000,250000,500000,1000000,10000000)
PLANS = dict(base=(6,0,.5),low=(4,0,.5),high=(11,390,.5),cash=(6,0,0))
FUND_FEE = .0005


def fund_data(days):
    file = ROOT/'LQDT_tqbr_h13a2.json'
    if not file.exists():
        block = fetch_paginated_history("history/engines/stock/markets/shares/boards/tqbr/securities/LQDT.json",
                                        "2026-06-22","2026-11-30")
        assert block["data"]
        file.write_text(json.dumps(block))
    rows = {}
    for board,data in [('TQTF',read(ROOT/'benchmarks.json')['LQDT']),('TQBR',read(file))]:
        for raw in data['data']:
            r = dict(zip(data['columns'],raw))
            d = r['TRADEDATE']
            if days[0]<=d<=days[-1]:
                assert d not in rows and r['BOARDID']==board and r['SECID']=='LQDT'
                assert r['OPEN']>0 and r['CLOSE']>0
                rows[d] = r
    assert days[0] in rows and days[-1] in rows
    prices,missing = [],[]
    for d in days:
        if d not in rows:
            missing.append(d)
        prices.append(rows[d]['CLOSE'] if d in rows else prices[-1])
    return rows[days[0]]['OPEN'],prices,dict(missing=missing,
        sha256=sha256(file.read_bytes()).hexdigest(),transition={d:rows[d]['CLOSE'] for d in
        ['2026-06-19','2026-06-22']},first=days[0],last=days[-1])


def fund(cap,share,opening,prices,tax):
    n = floor(cap*share/(opening*(1+FUND_FEE)))
    spent = n*opening*(1+FUND_FEE)
    values = [n*p for p in prices]
    values[-1] *= 1-FUND_FEE
    values[-1] -= tax*max(0,values[-1]-spent)
    return spent,values


def changes(values,cap):
    return [v/u-1 for v,u in zip(values,[cap]+values)]


def simulate(data,quotes,opening,prices,L,cap,plan,tax):
    days,_,rf,front,sig,i = data
    fee,monthly,share = PLANS[plan]
    fee /= 10000
    spent,units = fund(cap,share,opening,prices,tax)
    passive,out = fund(cap,1,opening,prices,tax)
    control = [cap-passive+x for x in out]
    cash = cap-spent
    nav = cap
    pos = {}
    logs,ratios = [],[]
    cost = turnover = taxable = paid = bills = 0.
    full = weeks = 0
    misses = {s:0 for s in front}
    wants = misses.copy()
    max_error = 0
    for t in range(i,len(days)):
        d,prev = days[t],days[t-1]
        reb = a.is_new_week(days,t,i)
        if reb:
            weeks += 1
            sv = {s:a.compute_signal_and_vol(*sig[s],t-1,L) for s in front}
            targets = a.compute_target_notionals(nav,{s:x[0] for s,x in sv.items()},
                                                  {s:x[1] for s,x in sv.items()},.2)
            missed = 0
        if t==i or d[:7]!=prev[:7]:
            cash -= monthly
            bills += monthly
        gross = pnl = 0.
        for s,series in front.items():
            c = series[t]
            old,q = pos.get(s,(c,0))
            roll = old['secid']!=c['secid']
            def unit(x):
                r = x['by_date'][prev]
                return r['CLOSE']*a.row_multiplier(r)
            def price(x):
                bar = quotes[x['secid']+'|'+d]
                assert bar['source']=='10:10_open'
                return bar['execPrice']
            def order(x,dq):
                if not dq:
                    return 0
                ratios.append(100*abs(dq)/quotes[x['secid']+'|'+d]['bar1010Vol'])
                return abs(dq)*price(x)*a.row_multiplier(x['by_date'][d])
            row = c['by_date'][d]
            assert a.is_valid_bar(row)
            mult = a.row_multiplier(row)
            if reb or roll:
                target = targets.get(s,0) if reb else q*unit(old)
                qty = round(target/unit(c))
                if reb and target:
                    wants[s] += 1
                    if not qty:
                        missed += 1
                        misses[s] += 1
                    max_error = max(max_error,abs(qty*unit(c)-target)/nav*100)
                turn = order(old,q)+order(c,qty) if roll else order(c,qty-q)
                turnover += turn
                cost += fee*turn
                pnl -= fee*turn
                if q:
                    pnl += q*(price(old)-old['by_date'][prev]['CLOSE'])*a.row_multiplier(old['by_date'][d])
                begin = price(c)
            else:
                qty = q
                begin = c['by_date'][prev]['CLOSE']
            pnl += qty*(row['CLOSE']-begin)*mult
            gross += abs(qty)*row['CLOSE']*mult
            pos[s] = c,qty
        if reb:
            full += missed==0 and len(targets)==7
        last = t==len(days)-1
        if last:
            pnl -= gross*fee
            cost += gross*fee
        taxable += pnl
        cash += pnl
        if last or days[t+1][:4]!=d[:4]:
            levy = max(0,taxable)*tax
            cash -= levy
            paid += levy
            taxable = 0.
        nav = cash+units[t-i]
        assert nav>0
        logs.append((nav,cash,gross))
    vals = [x[0] for x in logs]
    ret = changes(vals,cap)
    m = a.compute_performance_metrics(days[i:],vals,ret,[0]+rf[i+1:],cap)
    cover = {s:round(100*(1-misses[s]/wants[s]),2) for s in front}
    realized = 100*(1-sum(misses.values())/sum(wants.values()))
    short = {str(k):sum(c<g*k/100 for v,c,g in logs) for k in (20,30,40)}
    largest = max(ratios,default=0)
    result = dict(L=L,capital=cap,plan=plan,tax=tax,end=round(nav,2),total=m['totalReturnPct'],
        dd=m['maxDrawdownPct'],vsRusfar=m['excessReturnPct'],passiveEnd=round(control[-1],2),
        vsFund=round(100*(nav-control[-1])/cap,4),coverage=round(realized,2),byMarket=cover,
        fullWeeks=full,weeks=weeks,worstErrorPP=round(max_error,3),maxOrderPct=round(largest,3),
        shortageDays=short,minFreeRub=round(min(c-.2*g for v,c,g in logs),2),
        requiredMaxRatePct=round(min(100*c/g for v,c,g in logs if g),2),
        futuresFees=round(cost,2),subscription=bills,futuresTax=round(paid,2),
        operational=realized>=95 and min(cover.values())>=90 and short['20']==0 and largest<=10)
    if not tax:
        result['ci'] = a.block_bootstrap_ci(days[i:],[r-f for r,f in zip(ret,changes(control,cap))])
    return result,logs,control


def run():
    data = inputs()
    days = data[0][data[-1]:]
    quotes = read(OLD/'intraday_2024_2026_10m.json')
    opening,prices,info = fund_data(days)
    info.update(opening=opening,lastClose=prices[-1])
    prev = read(OUT/'h13a-review.json')['cases']
    records,daily = [],[]
    for cap in SIZES:
        for L in (20,60):
            for plan in PLANS:
                for tax in (0,.13):
                    row,logs,control = simulate(data,quotes,opening,prices,L,cap,plan,tax)
                    records.append(row)
                    if plan=='cash' and not tax and cap>=1000000:
                        assert abs(row['end']-prev[f'{L}_{cap}_1010_0']['finalEquityRub'])<.02
                    if plan=='base' and L==20 and not tax:
                        daily.extend((cap,d,round(v,2),round(c,2),round(g,2),round(h,2)) for d,(v,c,g),h in zip(days,logs,control))
    assert len(records)==80
    (OUT/'h13a2-results.json').write_text(json.dumps(dict(data=info,records=records),indent=2,allow_nan=False)+'\n')
    with (OUT/'h13a2-daily.csv').open('w',newline='') as f:
        w = csv.writer(f)
        w.writerow(['capital','date','equity','rubCash','grossNotional','fundOnly'])
        w.writerows(daily)


if __name__=='__main__':
    run()
