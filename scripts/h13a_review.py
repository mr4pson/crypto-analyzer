"""Audit of frozen H13a. No parameter search or trade submission."""
import csv
import json
from pathlib import Path
import h13a as a
import h13b as b

OUT = Path("docs/research")
ROOT = Path("tmp/h13")
OLD = Path("tmp/h13b")
FEE = .0006


def read(p):
    return json.loads(p.read_bytes())


def inputs(early=False):
    base = OLD if early else ROOT
    assets = b.H13B_SERIES if early else a.DATED_SERIES
    raw = {s:read(base/f"series_{s}.json") for s in assets}
    rates = read(base/"benchmarks.json")
    if early:
        days = b.build_h13b_calendar(raw)
        rate = b.build_rate_series(rates["MOEXREPO"],days)[0]
        schedule = b.build_front_schedule_h13b
    else:
        days = a.build_forts_calendar(raw,read(base/"perpetuals.json"))
        rate = a.build_rusfar_series(rates,days)
        schedule = a.build_front_schedule
    front = {s:schedule(x,days)[0] for s,x in raw.items()}
    signals = {s:a.build_signal_series(x,days) for s,x in front.items()}
    first = next(i for i,d in enumerate(days) if d >= (b.EVAL_START_DATE if early else a.HOLDOUT_START))
    return days,rate,a.compute_rf_daily_returns(days,rate),front,signals,first


def describe(days,values,rf,capital):
    ret = [v/u-1 for v,u in zip(values,[capital]+values)]
    m = a.compute_performance_metrics(days,values,ret,rf,capital)
    m["ci"] = a.block_bootstrap_ci(days,[r-f for r,f in zip(ret,rf)])
    return m


def baseline(data,L,tv=.2):
    days,rate,rf,front,sig,i = data
    if days[i].startswith("2014"):
        # H13b closes the outgoing silver position when the new contract has no print.
        x = b.simulate_ensemble(days,rf,front,sig,i,len(days)-1,6,"cta_ensemble",(L,),tv)
    else:
        x = a.simulate_portfolio(days,rate,rf,front,sig,i,len(days)-1,6,"cta",L,tv)
    m = x["metrics"]
    dr = [r-f for r,f in zip(x["dailyReturns"],x["rfReturns"])]
    m["ci"] = a.block_bootstrap_ci(x["dates"],dr)
    if days[i].startswith("2014"):
        k = next(j for j,d in enumerate(x["dates"]) if d>="2015")
        m["from2015"] = describe(x["dates"][k:],x["equities"][k:],x["rfReturns"][k:],x["equities"][k-1])
    return m


def ledger(data,L,capital,quotes,fraction=1,replicate=False):
    days,_,rf,front,sig,i = data
    cash = capital
    gross = 0
    pos = {}
    values,participation,large = [],[],[]
    fees = income = max_lev = 0
    for t in range(i,len(days)):
        d,prev = days[t],days[t-1]
        reb = a.is_new_week(days,t,i)
        targets = {}
        if reb:
            sv = {s:a.compute_signal_and_vol(*sig[s],t-1,L) for s in front}
            assert all(sv.values())
            targets = a.compute_target_notionals(cash,{s:x[0] for s,x in sv.items()},
                                                 {s:x[1] for s,x in sv.items()},.2)
        interest = fraction*max(0,cash-.2*gross)*rf[t] if t>i else 0
        income += interest
        cash += interest
        gross = 0
        for s,series in front.items():
            contract = series[t]
            old,q = pos.get(s,(contract,0))
            roll = old["secid"] != contract["secid"]
            def row(c,dt):
                r = c["by_date"][dt]
                assert a.is_valid_bar(r),(s,dt,c["secid"])
                return r
            def size(c):
                r = row(c,prev)
                return float(r["CLOSE"])*a.row_multiplier(r)
            def execution(c):
                if quotes is None:
                    return float(row(c,d)["OPEN"])
                info = quotes[c["secid"]+"|"+d]
                assert info["source"]=="10:10_open"
                return float(info["execPrice"])
            def charge(c,n):
                if n==0:
                    return 0
                if quotes is not None:
                    vol = quotes[c["secid"]+"|"+d]["bar1010Vol"]
                    assert vol>0
                    participation.append(100*abs(n)/vol)
                    if participation[-1]>10:
                        large.append(dict(date=d,contract=c["secid"],lots=abs(n),volume=vol,pct=participation[-1]))
                return FEE*abs(n)*execution(c)*a.row_multiplier(row(c,d))
            if reb or roll:
                if replicate:
                    notional = lambda c: execution(c)*a.row_multiplier(row(c,d))
                else:
                    notional = size
                target = targets.get(s,0) if reb else q*notional(old)
                qty = target/notional(contract)
                if not replicate:
                    qty = round(qty)
                costs = charge(old,q)+charge(contract,qty) if roll else charge(contract,qty-q)
                fees += costs
                cash -= costs
                if q:
                    cash += q*(execution(old)-row(old,prev)["CLOSE"])*a.row_multiplier(row(old,d))
                begin = execution(contract)
            else:
                qty = q
                begin = row(contract,prev)["CLOSE"]
            close = row(contract,d)["CLOSE"]
            mult = a.row_multiplier(row(contract,d))
            cash += qty*(close-begin)*mult
            gross += abs(qty)*close*mult
            pos[s] = (contract,qty)
        max_lev = max(max_lev,gross/cash)
        assert cash>.2*gross
        values.append(cash)
    reserve = gross*FEE if not replicate else 0
    values[-1] -= reserve
    m = describe(days[i:],values,[0]+rf[i+1:],capital)
    m.update(costs=fees,interest=income,exitReserve=reserve,maxLev=max_lev,
             orders=len(participation),above10pct=sum(p>10 for p in participation),
             large=large,maxBarPct=max(participation,default=None))
    return m,values


def run():
    data = inputs()
    saved = read(OUT/"h13a-results.json")["holdout"]
    original = {}
    for L,tv,reference in [(20,.2,saved["candidateStress"])]+[(r["lookback"],r["targetVol"],r["stress"]) for r in saved["neighborsStress"]]:
        m = baseline(data,L,tv)
        assert abs(m["finalEquityRub"]-reference["finalEquityRub"])<.01
        original[f"{L}_{tv}"] = m
        if tv==.2:
            check = ledger(data,L,10000000,None,replicate=True)[0]
            assert abs(check["finalEquityRub"]-m["finalEquityRub"])<.02
    quotes = read(OLD/"intraday_2024_2026_10m.json")
    cases,curves = {},{}
    for L in (20,60):
        for capital in (1000000,10000000):
            for session,fraction in [('open',1),('1010',1),('1010',.85),('1010',0)]:
                label = f"{L}_{capital}_{session}_{fraction}"
                cases[label],curves[label] = ledger(data,L,capital,quotes if session=='1010' else None,fraction)
    # Reconcile the H13b single-window engine with the original on shared data.
    days,_,rf,front,sig,i = data
    for L in (20,60):
        alt = b.simulate_ensemble(days,rf,front,sig,i,len(days)-1,6,"cta_ensemble",(L,),.2)
        assert abs(alt["metrics"]["finalEquityRub"]-original[f"{L}_0.2"]["finalEquityRub"])<.02
    for key,v in curves.items():
        initial = int(key.split('_')[1])
        assert abs(v[-1]-cases[key]["finalEquityRub"])<.01
        assert min(v)>0 and len(v)==741
        if key.endswith("_0"):
            assert cases[key]["interest"]==0
    archive = inputs(True)
    early = {str(L):baseline(archive,L) for L in (20,60)}
    result = dict(original=original,cases=cases,early=early)
    (OUT/"h13a-review.json").write_text(json.dumps(result,indent=2,allow_nan=False)+"\n")
    with (OUT/"h13a-review-daily.csv").open("w",newline="") as f:
        w = csv.writer(f)
        w.writerow(["date","RUSFAR_index",*curves])
        index = 1.
        for j,d in enumerate(data[0][data[-1]:]):
            if j:
                index *= 1+data[2][data[-1]+j]
            w.writerow([d,index,*[round(x[j],2) for x in curves.values()]])


if __name__=="__main__":
    run()
