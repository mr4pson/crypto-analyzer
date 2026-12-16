"""H17 continuous portfolio diagnostic, see docs/research/h17-protocol.md."""
import csv
import hashlib
import json
import math
from datetime import date
from pathlib import Path

import h13b as f
import h14 as r
from h16 import OUT, write

CAP = 10_000_000
ASSETS = tuple(f.H13B_SERIES)
GAPS = ("2020-09-11", "2020-09-14")
START = "2015-01-05"
END = "2026-11-30"
REPORT = Path("docs/research")


def read(path):
    return json.loads(path.read_bytes())


def check_files():
    for name, digest in read(OUT/"manifest.json").items():
        assert hashlib.sha256((OUT/name).read_bytes()).hexdigest() == digest
    for item in read(Path("tmp/h14/manifest.json"))["files"]:
        assert hashlib.sha256((Path("tmp/h14")/item["file"]).read_bytes()).hexdigest() == item["sha256"]


def prepare(omit=False, shift=False, archive=False):
    snapshots = read(REPORT/"h16-candles.json")
    cal = read(OUT/"fronts.json")["calendar"]
    if not omit:
        cal = sorted(set(cal).union(GAPS))
    fields = {}
    for a in ASSETS:
        cs = read(OUT/f"series_{a}.json")
        if shift and a == "BR":
            for code, old, new, _ in read(REPORT/"h16-results.json")["assets"]["BR"]["postExpiry"]:
                contract = next(c for c in cs if c["secid"] == code and c["effectiveLsttrade"] == old)
                contract["effectiveLsttrade"] = new
        front, _ = f.build_front_schedule_h13b(cs,cal)
        bars, prev, last_mult = {}, None, None
        sr, lr = [None]*len(cal), [None]*len(cal)
        for t,(d,c) in enumerate(zip(cal,front)):
            if c is None:
                if d>=START:
                    assert a=="SILV" and "2016-09-13"<=d<="2016-09-16"
                if prev and t==prev["roll_idx"]:
                    old = prev["by_date"].get(d)
                    if f.is_valid_bar(old):
                        bars[d] = dict(exit=old["OPEN"],prior=last_mult,mult=f.row_multiplier(old),code=prev["secid"])
                prev = None
                continue
            code = c["secid"]
            row = c["by_date"].get(d)
            if not archive and d=="2022-02-28":
                assert prev is c and row["SETTLEPRICE"]>0
                last_mult = f.row_multiplier(row)
                bars[d] = dict(mark=row["SETTLEPRICE"],code=code,mult=last_mult)
                continue
            if d in GAPS:
                o,_,_,cl,vol = snapshots[code]["ohlcv"][d]
                assert vol>0 and last_mult and prev is c
                m = last_mult
            elif f.is_valid_bar(row):
                o, cl, m = row["OPEN"], row["CLOSE"], f.row_multiplier(row)
            else:
                if d>=START:
                    assert a=="MIX" and "2022-03-02"<=d<="2022-03-23"
                    bars[d] = dict(mark=row["SETTLEPRICE"],code=code)
                continue
            old = prev["by_date"].get(d) if prev and prev is not c else None
            if prev and prev is not c and d>=START:
                assert f.is_valid_bar(old), (d,a)
            if prev and (prev is c or f.is_valid_bar(old)):
                endpoint = cl if prev is c else old["CLOSE"]
                sr[t] = (endpoint-last_close)/last_close
                lr[t] = math.log(endpoint/last_close)
            bars[d] = dict(code=code,op=o,close=cl,mult=m,prior=last_mult,
                           out_mult=f.row_multiplier(old) if f.is_valid_bar(old) else None,
                           out=old["OPEN"] if f.is_valid_bar(old) else None)
            prev,last_mult,last_close = c,m,cl
        fields[a] = (bars,sr,lr)
    first = cal.index(START)
    schedule = {}
    for t in range(first,len(cal)):
        d = cal[t]
        weekly = f.is_new_week(cal,t,first)
        if not archive and d in ("2022-02-28","2022-03-02"):
            weekly = d=="2022-03-02"
        targets = {}
        if weekly:
            conv,vol = {},{}
            for a,(bars,sr,lr) in fields.items():
                if "op" not in bars.get(d,{}):
                    continue
                sv = f.compute_ensemble_signal_and_vol(sr,lr,t-1)
                if sv is not None:
                    conv[a],vol[a] = sv
            targets = f.compute_ensemble_target_notionals(1.,conv,vol,f.PRIMARY_TARGET_VOL)
        schedule[d] = (weekly,targets,{a:b.get(d,{}) for a,(b,_,_) in fields.items()})
    return schedule


def trade(pos, b, goal, rate):
    """Independent account. None goal holds exposure, zero closes it."""
    qty,px,m,code = pos
    if not b:
        assert not qty
        return pos,0.,0.
    if "mark" in b:
        assert not qty or b["code"]==code
        m = b.get("mult",m)
        return (qty,b["mark"],m,code), qty*(b["mark"]-px)*m,0.
    if "exit" in b:
        assert not qty or b["code"]==code
        cost = abs(qty*b["exit"]*b["prior"])*rate
        return (0.,0.,0.,None),qty*(b["exit"]-px)*b["mult"]-cost,cost
    op,cl,cur,prior = b["op"],b["close"],b["mult"],b["prior"]
    roll = bool(qty and code!=b["code"])
    old_op = b["out"] if roll else op
    old_value = qty*old_op*prior
    if goal is None:
        new = old_value/(op*prior) if roll else qty
    else:
        new = goal/(op*prior)
    cost = rate*((abs(old_value)+abs(new*op*prior)) if roll else abs(new-qty)*op*prior)
    pnl = qty*(old_op-px)*(b["out_mult"] if roll else cur)+new*(cl-op)*cur-cost
    return (new,cl,cur,b["code"]),pnl,cost


def futures(ds,schedule,bps,eff):
    pos = {a:(0.,0.,0.,None) for a in ASSETS}
    nav,events = [],{}
    eq = CAP
    gross = costs = peak = interest = 0.
    breaches = 0
    for i in range(ds["devIdx"],len(ds["calendar"])):
        d = ds["calendar"][i]
        before = eq
        income = max(0.,eq-f.MARGIN_RATE*gross)*eff*ds["rfDaily"][i] if nav else 0.
        eq += income
        interest += income
        if d in schedule:
            weekly,targets,bars = schedule[d]
            for a,b in bars.items():
                goal = before*targets.get(a,0) if weekly else None
                old = pos[a]
                pos[a],pnl,cost = trade(old,b,goal,bps/1e4)
                costs += cost
                eq += pnl
                if (a=="SILV" and "2016-09-13"<=d<="2016-09-19") or (a=="MIX" and "2022-02-28"<=d<="2022-03-25"):
                    events[d]=dict(asset=a,priorQty=old[0],qty=pos[a][0],pnl=pnl,price=pos[a][1])
        gross = sum(abs(q*p*m) for q,p,m,_ in pos.values())
        assert eq>0
        peak = max(peak,gross/eq)
        breaches += int(eq<=gross*f.MARGIN_RATE)
        nav.append(eq)
    return nav,dict(costs=costs,interest=interest,maxGross=peak,marginBreaches=breaches,events=events)

def draw(values,dates,initial):
    high = initial
    peak = trough = None
    worst = 0.
    high_date = "before start"
    for d,v in zip(dates,values):
        if v>=high:
            high,high_date = v,d
        if 1-v/high>worst:
            worst,peak,trough,level = 1-v/high,high_date,d,high
    recovered = next((d for d,v in zip(dates,values) if d>trough and v>=level),None) if trough else None
    return dict(dd=round(worst*100,4),peak=peak,trough=trough,recovered=recovered)


def describe(dates,curves):
    years = sorted({d[:4] for d in dates})
    months = sorted({d[:7] for d in dates})
    def periods(n):
        return {d[:n]:i for i,d in enumerate(dates)}
    ends,me = periods(4),periods(7)
    ret = {k:[b/a-1 for a,b in zip([CAP]+v,v)] for k,v in curves.items()}
    result = {}
    span = (date.fromisoformat(dates[-1])-date.fromisoformat(dates[0])).days
    for k,v in curves.items():
        prev = CAP
        years_out = {}
        lo = 0
        for y in years:
            end = ends[y]
            years_out[y] = dict(total=round(100*(v[end]/prev-1),5),
                                **draw(v[lo:end+1],dates[lo:end+1],prev))
            prev,lo = v[end],end+1
        e = [-1]+[me[m] for m in months]
        base = [*curves["cash"],CAP]
        ext = [*v,CAP]
        result[k] = dict(total=round(100*(v[-1]/CAP-1),5),final=v[-1],
                         cagr=round(100*((v[-1]/CAP)**(365.25/span)-1),5),
                         wins=sum(ext[b]/ext[a]>base[b]/base[a] for a,b in zip(e,e[1:])),
                         months=len(months),years=years_out,**draw(v,dates,CAP))
        if k!="cash":
            for ref in (["cash","control"] if k=="mix" else ["cash"]):
                diff = [a-b for a,b in zip(ret[k],ret[ref])]
                best = max(years,key=lambda y:years_out[y]["total"]-result[ref]["years"][y]["total"])
                def without(name):
                    return 100*(math.prod(1+x for d,x in zip(dates,ret[name]) if d[:4]!=best)-1)
                result[k]["vs_"+ref] = dict(ci=f.block_bootstrap_ci(dates,diff,10000,1717),
                                            remove=best,withoutBest=without(k),refWithoutBest=without(ref))
    return result


def run():
    check_files()
    ds = r.build_h14_dataset(Path("tmp/h14"))
    lo,hi = ds["devIdx"],len(ds["calendar"])-1
    dates = ds["calendar"][lo:]
    normal = prepare()
    assert dates[0]==START and dates[-1]==END and set(dates)-set(normal)=={"2022-03-01"}
    assert not set(normal)-set(dates)
    results = {}
    for key,fc,rc,fees in [("base",3,10,False),("stress",6,20,False),("adjusted",6,20,True),
                           ("omit",6,20,True),("shift",6,20,True),("archive",6,20,True)]:
        schedule = prepare(omit=True) if key=="omit" else prepare(shift=True) if key=="shift" else (
            prepare(archive=True) if key=="archive" else normal)
        fut,audit = futures(ds,schedule,fc,.85 if fees else 1.)
        def spot(kind):
            sim = r.simulate_h14(ds,lo,hi,rc,kind,initial_capital=CAP,apply_ter=fees)
            assert sim["dates"]==dates
            return sim["equities"]
        cash,rot = spot("rusfar_only"),spot("rotation")
        def mix(other):
            return [(a+b)/2 for a,b in zip(fut,other,strict=True)]
        curves = dict(cash=cash,H13b=fut,H14=rot,control=mix(cash),mix=mix(rot))
        stats = describe(dates,curves)
        results[key] = dict(portfolios=stats,futures=audit)
        print(key,[(k,round(v["total"],2),v["dd"]) for k,v in stats.items()])
        if key=="adjusted":
            with (REPORT/"h17-daily.csv").open("w",newline="",encoding="utf-8") as file:
                writer = csv.writer(file,lineterminator="\n")
                writer.writerow(["date",*curves])
                for d,*row in zip(dates,*curves.values(),strict=True):
                    writer.writerow([d,*[round(x,4) for x in row]])
    write(REPORT/"h17-results.json",results)


if __name__=="__main__":
    run()
