"""H15: descriptive comparison of existing accounts on shared closes."""
import json
import math
import statistics
from itertools import accumulate
from operator import mul
from pathlib import Path

import h13b as f
import h14 as r


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def futures_inputs(recent):
    root = Path("tmp/h13" if recent else "tmp/h13b")
    names = f.H13_DATED_SERIES if recent else f.H13B_SERIES
    series = {a: load(root / f"series_{a}.json") for a in names}
    bench = load(root / "benchmarks.json")
    prices = None
    if recent:
        dates = f.build_forts_calendar(series, load(root / "perpetuals.json"))
        rates = f.build_rusfar_series(bench, dates)
        start = f.HOLDOUT_START
        schedule = f.build_front_schedule
        bars = load(Path("tmp/h13b/intraday_2024_2026_10m.json"))
        prices = {tuple(k.split("|")): float(v["execPrice"]) for k, v in bars.items()
                  if f.is_pos_finite(v.get("execPrice"))}
        assert len(prices) == 1301
    else:
        dates = f.build_h13b_calendar(series)
        rates, _ = f.build_rate_series(bench["MOEXREPO"], dates)
        start = f.EVAL_START_DATE
        schedule = f.build_front_schedule_h13b
    fronts = {a: schedule(series[a], dates)[0] for a in names}
    signals = {a: f.build_signal_series(fronts[a], dates) for a in names}
    i = next(i for i, d in enumerate(dates) if d >= start)
    return (dates, f.compute_rf_daily_returns(dates, rates), fronts, signals, i, len(dates)-1), prices


def align(accounts):
    paths = {}
    for key, sim in accounts.items():
        dates = sim["dates"]
        assert dates == sorted(set(dates))
        nav = accumulate((1+x for x in sim["dailyReturns"]), mul)
        paths[key] = dict(zip(dates, nav, strict=True))
    common = sorted(set.intersection(*(set(p) for p in paths.values())))
    curves = {k: [p[d]/p[common[0]] for d in common] for k, p in paths.items()}
    for key, other in [("mix", "H14"), ("control", "cash")]:
        curves[key] = [(x+y)/2 for x, y in zip(curves["H13b"], curves[other])]
    return common, curves


def describe(accounts):
    dates, curves = align(accounts)
    ret = {k: [b/a-1 for a,b in zip(v,v[1:])] for k,v in curves.items()}
    dd = {k: [1-x/p for x,p in zip(v,accumulate(v,max))] for k,v in curves.items()}
    excess = {k: [a-b for a,b in zip(v,ret["cash"])] for k,v in ret.items()}
    ends = [0]+[i for i in range(1,len(dates)) if i==len(dates)-1 or dates[i][:7]!=dates[i+1][:7]]
    out = {"start":dates[0],"end":dates[-1],"intervals":len(dates)-1,"months":len(ends)-1,
           "corr":round(statistics.correlation(excess["H13b"],excess["H14"]),4),
           "bothUnderwaterPct":round(100*sum(a>0 and b>0 for a,b in zip(dd["H13b"],dd["H14"]))/(len(dates)-1),2)}
    for k,v in curves.items():
        t = dd[k].index(max(dd[k]))
        peak = max(v[:t+1])
        recovery = next((dates[j] for j in range(t+1,len(v)) if v[j]>=peak),None)
        cash = curves["cash"]
        out[k] = dict(total=round(100*(v[-1]-1),3),maxDD=round(100*max(dd[k]),3),
                      trough=dates[t] if t else None,recovery=recovery if t else None,
                      wins=sum(v[b]/v[a]>cash[b]/cash[a] for a,b in zip(ends,ends[1:])))
        out[k]["withoutYearPct"] = {y:round(100*(math.prod(1+x for d,x in zip(dates[1:],ret[k])
                                              if d[:4]!=y)-1),3) for y in sorted({d[:4] for d in dates})}
        if k!="mix":
            diff = [a-b for a,b in zip(ret["mix"],ret[k])]
            out[k]["mixMinusThisBps"] = f.block_bootstrap_ci(dates[1:],diff,10000,1515)
    assert abs(out["mix"]["total"]-(out["H13b"]["total"]+out["H14"]["total"])/2)<.002
    return out


def run():
    ds = r.build_h14_dataset(Path("tmp/h14"))
    results = {}
    for recent in (False, True):
        args, prices = futures_inputs(recent)
        i,j = (ds["holdoutIdx"],len(ds["calendar"])-1) if recent else (ds["devIdx"],ds["holdoutIdx"]-1)
        for label,fc,rc,fees in [("base",3,10,False),("stress",6,20,False),("adjusted",6,20,True)]:
            futures = f.simulate_ensemble(*args,fc,"cta_ensemble",f.PRIMARY_LOOKBACKS,f.PRIMARY_TARGET_VOL,
                                          collateral_eff=.85 if fees else 1.,exec_price_overrides=prices)
            rot = r.simulate_h14(ds,i,j,rc,"rotation",mode="equal_pass",lookback_months=6,apply_ter=fees)
            cash = r.simulate_h14(ds,i,j,rc,"rusfar_only",apply_ter=fees)
            if label=="stress":
                assert abs(futures["metrics"]["totalReturnPct"]-(93.39 if recent else 98.15))<.02
                assert abs(rot["metrics"]["totalReturnPct"]-(119.19 if recent else 89.55))<.02
            result = describe({"H13b":futures,"H14":rot,"cash":cash})
            key = result["start"]+"-"+label
            results[key] = result
            print(key,result["end"],result["corr"],[(k,result[k]["total"],result[k]["maxDD"]) for k in ("H13b","H14","cash","mix","control")])
    Path("docs/research/h15-results.json").write_text(json.dumps(results,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    run()
