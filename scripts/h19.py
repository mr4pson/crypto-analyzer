"""H19. Diagnostic yield grid on H18 paths, no order placement."""
import csv
from pathlib import Path
import h18 as h
from h18 import sim


def charge(gain):
    return .13*min(max(0,gain),2400000)+.15*max(0,gain-2400000)


def after_tax(total,annual):
    # Fixed pretax returns. Does not resize futures after tax withdrawals.
    value = total
    for rate in annual.values():
        change = value*rate/100
        value += change-charge(change)
    return value


def threshold(premiums):
    return next((5*i for i in range(len(premiums)) if min(premiums[i:])>0),None)


def run():
    sim.check_files()
    ds = sim.r.build_h14_dataset(Path("tmp/h14"))
    lo = ds["devIdx"]
    dates = ds["calendar"][lo:]
    plan = sim.prepare()
    days = [(d,rf,plan.get(d)) for d,rf in zip(dates,ds["rfDaily"][lo:],strict=True)]
    money = sim.r.simulate_h14(ds,lo,len(ds["calendar"])-1,6,"rusfar_only",apply_ter=True)["equities"]
    ref = {(x["scenario"],x["portfolio"],x["capital"]):x for x in sim.read(sim.REPORT/"h18-results.json")}
    grid,summary,taxes = [],[],[]
    for name in ("reference","stress"):
        runs = {}
        for total in h.AMOUNTS:
            cash = [x*total/sim.CAP for x in money]
            for label,cap in (("H13b",total),("control",total//2)):
                prem = []
                for pct in range(0,101,5):
                    key = (cap,pct)
                    if key not in runs:
                        runs[key] = h.replay(days,cap,*h.SCENARIOS[name],eff=pct/100)
                    fut,audit = runs[key]
                    if fut is None:
                        raise ValueError((name,cap,pct,audit))
                    nav = fut if label=="H13b" else [x+y/2 for x,y in zip(fut,cash,strict=True)]
                    row = h.metrics(nav,total,dates,cash,False)
                    prem.append(row["premiumPP"])
                    grid.append(dict(scenario=name,portfolio=label,capital=total,rateSharePct=pct,
                                     cagr=row["cagr"],premiumPP=prem[-1],coverage=audit["fillPct"],dd=row["dd"]))
                    if pct==85:
                        assert abs(row["final"]-ref[name,label,total]["final"])<.001
                        if total==3000000:
                            taxes.append(dict(scenario=name,portfolio=label,pretax=nav[-1],
                                          annual=after_tax(total,row["annual"])))
                summary.append(dict(scenario=name,portfolio=label,capital=total,
                                    threshold=threshold(prem),downSteps=sum(y<x for x,y in zip(prem,prem[1:])),
                                    premium85=prem[17],premium100=prem[-1]))
    money3 = [x*.3 for x in money]
    taxes.append(dict(portfolio="cash",pretax=money3[-1],
                      annual=after_tax(3000000,h.metrics(money3,3000000,dates,money3,False)["annual"]),
                      deferred=money3[-1]-charge(money3[-1]-3000000)))
    sim.write(sim.REPORT/"h19-results.json",dict(summary=summary,taxes=taxes))
    with (sim.REPORT/"h19-grid.csv").open("w",encoding="utf-8",newline="") as stream:
        writer=csv.DictWriter(stream,fieldnames=list(grid[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(grid)
    print(len(grid),"grid points, 28 matches with H18")


if __name__=="__main__":
    run()
