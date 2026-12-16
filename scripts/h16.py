"""H16: deterministic audit of local ISS archives. No P&L."""
import hashlib
import json
import statistics
from datetime import date
from pathlib import Path

import h13 as h
from h13b import H13B_SERIES, build_front_schedule_h13b

OUT = Path("tmp/h16")


def in_window(d):
    return "2020-01-01" <= d < "2024-01-01"


def verified(root, name, hashes):
    path = Path("tmp") / root
    files = json.loads((path / "manifest.json").read_bytes())["files"]
    expected = next(x["sha256"] for x in files if x["file"] == name)
    raw = (path / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError(f"Bad hash: {root}/{name}")
    hashes[f"{root}/{name}"] = expected
    return json.loads(raw)


def merge(parts):
    merged = {}
    seen = set()
    joined = []
    for c in parts:
        exp = c.get("effectiveLsttrade") or c["description"]["LSTTRADE"]
        key = (c["secid"], exp[:4])
        if key in merged:
            joined.append(c["secid"])
        target = merged.setdefault(key, dict(c, effectiveLsttrade=exp, data=[]))
        if exp != target["effectiveLsttrade"] or c["columns"] != target["columns"]:
            raise ValueError(f"Metadata conflict {key}")
        idx = c["columns"].index("TRADEDATE")
        for row in c["data"]:
            dt = row[idx]
            if (key,dt) in seen or not -10 <= (date.fromisoformat(exp)-date.fromisoformat(dt)).days <= 1100:
                raise ValueError(f"Duplicate or invalid year {key} {dt}")
            seen.add((key,dt))
            target["data"].append(row)
        target["data"].sort(key=lambda row: row[idx])
    return list(merged.values()), joined


def summarize(rows, rolls):
    missing = [d for d,x in rows.items() if not h.is_valid_bar(x)]
    valid = [x for x in rows.values() if h.is_valid_bar(x)]
    values = [x["VALUE"] for x in valid]
    pairs = [h.implied_multipliers(x) for x in valid]
    both = [(a,b) for a,b in pairs if a and b]
    bad = [x for x in rolls if not (x["outgoingValid"] and x["incomingValid"])]
    def pct(n,m):
        return 100*n/m if m else 0
    checks = {
        "coverage": (pct(len(valid),len(rows)),99),
        "rollPct": (pct(len(rolls)-len(bad),len(rolls)),98),
        "multPct": (pct(sum(bool(a or b) for a,b in pairs),len(valid)),99),
        "agreement": (pct(sum(abs(a-b)/a<=.02 for a,b in both),len(both)),95),
        "medianRub": (statistics.median(values) if values else 0,500e6),
        "p10Rub": (h.percentile(values,.1) or 0,100e6)}
    return dict(valid=len(valid),missing=missing,rolls=len(rolls),badRolls=bad,
                paired=len(both),failed=[k for k,(x,y) in checks.items() if x<y],
                **{k:round(x,4) for k,(x,_) in checks.items()})


def write(path, data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")


def run():
    OUT.mkdir(exist_ok=True,parents=True)
    hashes, series, joined = {}, {}, {}
    recent = {a:verified("h13",f"series_{a}.json",hashes) for a in h.DATED_SERIES}
    extended = h.build_forts_calendar(recent,verified("h13","perpetuals.json",hashes))
    for a in H13B_SERIES:
        name = f"series_{a}.json"
        series[a],joined[a] = merge(verified("h13b",name,hashes)+recent[a])
        write(OUT/name,series[a])
    cal = sorted({row[c["columns"].index("TRADEDATE")] for cs in series.values() for c in cs
                  for row in c["data"] if h.is_pos_finite(row[c["columns"].index("VOLUME")])})
    dates = list(filter(in_window,cal))
    extra = set(filter(in_window,extended))
    rf = verified("h13","benchmarks.json",hashes)["RUSFAR"]
    rates = {x["TRADEDATE"] for x in (dict(zip(rf["columns"],row)) for row in rf["data"])
             if in_window(x["TRADEDATE"]) and h.is_pos_finite(x["CLOSE"])}
    audit = dict(sourceHashes=hashes,joined=joined,first=cal[0],last=cal[-1],days=len(dates),
                 extendedOnly=sorted(extra-set(dates)),fiveOnly=sorted(set(dates)-extra),
                 ratesOnly=sorted(rates-set(dates)),missingRate=sorted(set(dates)-rates),
                 longGaps=[[a,b] for a,b in zip(dates,dates[1:])
                           if (date.fromisoformat(b)-date.fromisoformat(a)).days>5],assets={})
    front_map = {}
    for a,cs in series.items():
        front,rolls = build_front_schedule_h13b(cs,cal)
        front_map[a] = [c["secid"] if c else None for c in front]
        rows = {d:c["by_date"].get(d) if c else None for d,c in zip(cal,front)}
        sub = {d:rows[d] for d in dates}
        result = summarize(sub,[x for x in rolls if in_window(x["date"])])
        result["postExpiry"] = [[c["secid"],c["effectiveLsttrade"],r[1],r[9]] for c in cs for r in c["data"]
                                if r[1]>c["effectiveLsttrade"] and h.is_pos_finite(r[9])]
        result["outsideMissing"] = [d for d,x in rows.items() if d>="2015" and not in_window(d) and not h.is_valid_bar(x)]
        result["outsideBadRolls"] = [x for x in rolls if x["date"]>="2015" and not in_window(x["date"])
                                     and not (x["outgoingValid"] and x["incomingValid"])]
        result["boundaries"] = {d:front_map[a][cal.index(d)] for d in
                                [cal[cal.index(dates[0])-1],dates[0],dates[-1],cal[cal.index(dates[-1])+1]]}
        result["marchRolls"] = [x for x in rolls if x["date"].startswith("2022-03")]
        result["crisis"] = {d:dict(secid=c["secid"] if c else None,
                            **{k:(rows[d] or {}).get(k) for k in ("VOLUME","OPEN","CLOSE","SETTLEPRICE")})
                            for d,c in zip(cal,front) if "2022-02-21"<=d<="2022-03-31"}
        audit["assets"][a] = result
        print(a,result["valid"],result["rolls"],result["failed"])
    audit["passed"] = all(not v["failed"] for v in audit["assets"].values())
    audit["unconditionalReplay"] = audit["passed"] and not any(
        v["missing"] or v["badRolls"] or v["outsideMissing"] or v["outsideBadRolls"]
        for v in audit["assets"].values()) and not audit["extendedOnly"] and not audit["fiveOnly"]
    # Keep the preregistered output intact. Additional ISS candles prove two
    # sessions missing from every history series. Count them without fabricating bars.
    candles = json.loads(Path("docs/research/h16-candles.json").read_bytes())
    extra_dates = sorted({d for item in candles.values() for d,bar in item["ohlcv"].items()
                          if in_window(d) and d not in cal and bar[4]>0})
    expanded = sorted(set(cal).union(extra_dates))
    diagnostic = {}
    for a,cs in series.items():
        front,rolls = build_front_schedule_h13b(cs,expanded)
        rows = {d:c["by_date"].get(d) if c else None for d,c in zip(expanded,front) if in_window(d)}
        stat = summarize(rows,[x for x in rolls if in_window(x["date"])])
        stat["recoveredOHLCV"] = {}
        for d in extra_dates:
            code = front[expanded.index(d)]["secid"]
            stat["recoveredOHLCV"][d] = [code,candles[code]["ohlcv"][d]]
        diagnostic[a] = stat
    audit["supplement"] = dict(addedDates=extra_dates,assets=diagnostic)
    if extra_dates:
        audit["unconditionalReplay"] = False
    write(OUT/"fronts.json",dict(calendar=cal,fronts=front_map))
    write(OUT/"manifest.json",{name:hashlib.sha256((OUT/name).read_bytes()).hexdigest()
                               for name in ["fronts.json"]+[f"series_{a}.json" for a in series]})
    write(Path("docs/research/h16-results.json"),audit)


if __name__=="__main__":
    run()
