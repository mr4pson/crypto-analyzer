"""H18 integer execution audit, see docs/research/h18-protocol.md."""
import csv
import json
import math
from datetime import date
from pathlib import Path

import h17 as sim

AMOUNTS = (100000,250000,500000,1000000,3000000,5000000,10000000)
SCENARIOS = dict(low=(.2,3), reference=(.2,6), margin=(.4,6), cost=(.2,12),
                 stress=(.4,12), severe=(.6,12), nearest=(.2,6,True), noInterest=(.2,6,False,0))
EMPTY = (0,0.,0.,None)


def lots(raw,nearest=False,cap=None):
    n = math.floor(abs(raw)+(.5 if nearest else 0))
    if cap is not None:
        n = min(n,math.floor(cap))
    return -n if raw<0 else n


def size(pos,bars,weekly,targets,previous,eq,margin,rate,nearest):
    """Estimate at OPEN using prior multipliers. Keep halted inventory locked."""
    locked = fixed_turn = 0.
    units,desired,kept = {},{},{}
    for a,b in bars.items():
        qty,px,m,code = pos[a]
        if "op" not in b and "exit" not in b:
            locked += abs(qty*px*m)
            continue
        if "exit" in b:
            eq += qty*(b["exit"]-px)*b["prior"]
            fixed_turn += abs(qty*b["exit"]*b["prior"])
            continue
        roll = qty!=0 and code!=b["code"]
        old_op = b["out"] if roll else b["op"]
        eq += qty*(old_op-px)*b["prior"]
        unit = b["op"]*b["prior"]
        units[a] = unit
        kept[a] = 0 if roll else qty
        if roll:
            fixed_turn += abs(qty*old_op*b["prior"])
        if weekly:
            desired[a] = lots(previous*targets.get(a,0)/unit,nearest,
                              .5*previous/unit if nearest else None)
        elif roll:
            desired[a] = lots(qty*old_op/b["op"],nearest)
        else:
            desired[a] = qty
    def assess(q):
        fees = rate*(fixed_turn+sum(abs(q[a]-kept[a])*u for a,u in units.items()))
        gross = locked+sum(abs(q[a])*u for a,u in units.items())
        return eq-fees,gross
    out = desired.copy()
    reduced = False
    while True:
        net,gross = assess(out)
        entry = weekly or fixed_turn>0 or reduced
        limit = min(.8/margin,2 if entry else math.inf)*net
        if net<=0 or locked*margin>=net:
            return None,True,True
        if gross<=limit+1e-8 or gross<=locked:
            return out,reduced,margin*gross>.8*net+1e-8
        scale = max(0.,(limit-locked)/(gross-locked))
        smaller = {a:math.trunc(n*scale) for a,n in out.items()}
        assert smaller!=out
        out,reduced = smaller,True


def settle(pos,b,q,rate):
    if "op" not in b:
        return sim.trade(pos,b,None,rate)
    qty,px,_,code = pos
    rolled = bool(qty and code!=b["code"])
    old_op = b["out"] if rolled else b["op"]
    old_mult = b["out_mult"] if rolled else b["mult"]
    if rolled:
        turn = (abs(qty*old_op)+abs(q*b["op"]))*b["prior"]
    else:
        turn = abs(q-qty)*b["op"]*b["prior"]
    fee = turn*rate
    pnl = qty*(old_op-px)*old_mult + q*(b["close"]-b["op"])*b["mult"] - fee
    return (q,b["close"],b["mult"],b["code"]),pnl,fee


def replay(days,capital,margin,bps,nearest=False,eff=.85):
    eq = capital
    pos = dict.fromkeys(sim.ASSETS,EMPTY)
    rate = bps/10000
    nav = []
    counts = {a:dict(goals=0,filled=0,fees=0.,net=0.) for a in pos}
    gross = income = costs = 0.
    min_free = 1.
    cuts = breaches = open_short = 0
    for d,rf,session in days:
        prev = eq
        credit = max(0.,eq-margin*gross)*eff*rf if nav else 0.
        income += credit
        eq += credit
        if session:
            weekly,targets,bars = session
            sizes,cut,short = size(pos,bars,weekly,targets,prev,eq,margin,rate,nearest)
            if sizes is None:
                return None,dict(stop=d,reason="open")
            cuts += cut
            open_short += short
            for a,b in bars.items():
                q = sizes.get(a,0)
                data = counts[a]
                if weekly and targets.get(a,0) and "op" in b:
                    data["goals"] += 1
                    data["filled"] += int(q!=0)
                pos[a],pnl,fee = settle(pos[a],b,q,rate)
                eq += pnl
                costs += fee
                data["fees"] += fee
                data["net"] += pnl
        gross = sum(abs(q*p*m) for q,p,m,_ in pos.values())
        if eq<=margin*gross:
            return None,dict(stop=d,reason="close")
        free = 1-margin*gross/eq
        min_free = min(min_free,free)
        breaches += int(free<.2-1e-10)
        nav.append(eq)
    assert abs(eq-capital-income-sum(x["net"] for x in counts.values()))<.001
    goals = sum(x["goals"] for x in counts.values())
    filled = sum(x["filled"] for x in counts.values())
    return nav,dict(goals=goals,filled=filled,fillPct=100*filled/goals,fees=costs,
                    interest=income,minFreePct=100*min_free,cuts=cuts,closeBelowReserve=breaches,
                    openBelowReserve=open_short,byAsset=counts)


def changes(nav,capital):
    return [b/a-1 for a,b in zip([capital]+nav,nav)]


def metrics(nav,capital,dates,cash,interval):
    years = (date.fromisoformat(dates[-1])-date.fromisoformat(dates[0])).days/365.25
    def cagr(x):
        return 100*((x[-1]/capital)**(1/years)-1)
    cuts = {d[:7]:i for i,d in enumerate(dates)}
    yend = {d[:4]:i for i,d in enumerate(dates)}
    wins = 0
    p,c = capital,capital
    for i in cuts.values():
        wins += int(nav[i]/p>cash[i]/c)
        p,c = nav[i],cash[i]
    annual = {}
    p = capital
    for y,i in yend.items():
        annual[y] = 100*(nav[i]/p-1)
        p = nav[i]
    out = dict(final=nav[-1],cagr=cagr(nav),premiumPP=cagr(nav)-cagr(cash),
               wins=wins,annual=annual,**sim.draw(nav,dates,capital))
    if interval:
        diff = [x-y for x,y in zip(changes(nav,capital),changes(cash,capital))]
        out["ci"] = sim.f.block_bootstrap_ci(dates,diff,10000,1818)
    return out

def run():
    sim.check_files()
    ds = sim.r.build_h14_dataset(Path("tmp/h14"))
    lo = ds["devIdx"]
    dates = ds["calendar"][lo:]
    schedule = sim.prepare()
    days = [(d,rf,schedule.get(d)) for d,rf in zip(dates,ds["rfDaily"][lo:],strict=True)]
    money = sim.r.simulate_h14(ds,lo,len(ds["calendar"])-1,6,"rusfar_only",apply_ter=True)["equities"]
    ref = sim.read(sim.REPORT/"h17-results.json")["adjusted"]["portfolios"]
    assert abs(money[-1]-ref["cash"]["final"])<.01
    report,table = [],[]
    for name,args in SCENARIOS.items():
        sims = {}
        for total in AMOUNTS:
            cash = [x*total/sim.CAP for x in money]
            for label,capital in (("H13b",total),("control",total//2)):
                if capital not in sims:
                    sims[capital] = replay(days,capital,*args)
                fut,audit = sims[capital]
                row = dict(scenario=name,portfolio=label,capital=total,futuresCapital=capital,audit=audit)
                report.append(row)
                if fut is None:
                    print("STOP",name,total,label,audit)
                    continue
                nav = fut if label=="H13b" else [x+y/2 for x,y in zip(fut,cash,strict=True)]
                stats = metrics(nav,total,dates,cash,name in ("reference","stress"))
                stats["deltaH17PP"] = stats["cagr"]-ref[label]["cagr"]
                row.update(stats)
                table.append(dict(scenario=name,portfolio=label,capital=total,futuresCapital=capital,
                    **{k:round(stats[k],5) for k in ("final","cagr","premiumPP","deltaH17PP","dd","wins")},
                    **{k:round(audit[k],5) for k in ("fillPct","goals","filled","fees","interest","minFreePct",
                                                      "cuts","closeBelowReserve","openBelowReserve")},
                    **stats.get("ci",{})))
    sim.write(sim.REPORT/"h18-results.json",report)
    with (sim.REPORT/"h18-summary.csv").open("w",encoding="utf-8",newline="") as file:
        w = csv.DictWriter(file,fieldnames=list(dict.fromkeys(k for row in table for k in row)),lineterminator="\n")
        w.writeheader()
        w.writerows(table)
    print("Completed",len(table),"of",len(report))


if __name__=="__main__":
    run()
