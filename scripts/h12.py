"""H12: prespecified isolated hedge economics. No portfolio or orders."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from math import ceil, isfinite
from pathlib import Path
from statistics import mean, median
import sys

import numpy as np

from h12_data import ROOT, START, END, HOUR, key, rows, stamp
from h12_gaps import SLOT

LIMIT = (END-START)//HOUR
BASE = datetime(2024, 1, 1, tzinfo=timezone.utc)
HOLD = 7*24
CAPITAL = 1000
CARRY = CAPITAL*.03*7/365
# Binance notices cb525a5fbb954935afc77630fc5bd0cc and b7b3a116013145569a9850f197c8cbe4.
# Exclude the settlement hour and the partial 11:45 UTC launch hour.
SLP_PAUSE = range((datetime(2024, 5, 15, tzinfo=timezone.utc)-BASE).days*24+9,
                  (datetime(2025, 7, 23, tzinfo=timezone.utc)-BASE).days*24+12)


def date(hour):
    return (BASE+timedelta(hours=hour)).strftime("%Y-%m-%dT%HZ")


def load(symbol, calendar):
    digest = sha256()
    data = {}
    for kind, months in calendar.items():
        tape = data[kind] = {}
        for month in months:
            name = key(symbol, kind, month)
            check = (ROOT/kind/(Path(name).name+".CHECKSUM")).read_text().split()[0]
            digest.update(f"{name} {check}\n".encode())
            for row in rows(symbol, kind, month):
                t = stamp(row[0])-START
                h = round(t/HOUR)
                if abs(t-h*HOUR) > (60000 if kind == "funding" else 0) or h in tape:
                    raise ValueError((symbol, kind, h, row[0]))
                if kind == "funding":
                    interval, rate = int(row[1]), float(row[2])
                    if not 0 < interval <= 24 or not isfinite(rate):
                        raise ValueError((symbol, h, row))
                    tape[h] = (interval, rate)
                else:
                    o, high, low, c, volume = map(float, [*row[1:5], row[7]])
                    if not (0 < low <= min(o, c) <= max(o, c) <= high < float("inf")
                            and 0 <= volume < float("inf")):
                        continue
                    if kind != "mark" and (volume == 0 or int(row[8]) <= 0):
                        continue
                    tape[h] = (o, high, c, volume)
    return data, digest.hexdigest()


def funding_gaps(rates, end):
    """Flag uncovered hours and cadence inconsistencies; never impute a missing payment."""
    invalid = set()
    stamps = sorted(rates)
    for a, b in zip(stamps, stamps[1:]):
        if b-a not in (rates[a][0], rates[b][0]):
            invalid.update(range(a+1, b+1))
    last = stamps[-1]
    invalid.update(range(last+rates[last][0], end+1))
    return invalid


def candidates(data, gaps, limit=LIMIT):
    rates = data["funding"]
    next_signal = 0
    for t in range(0, limit-HOLD-1, 24):
        if t < next_signal or t not in rates or any(h in gaps for h in range(t-23, t+1)):
            continue
        if t-24 not in rates:
            continue
        previous = sum(rates[h][1] for h in range(t-23, t+1) if h in rates)
        if previous < .0015-1e-14:
            continue
        if not all(all(h in data[k] for h in range(t-24, t))
                   and sum(data[k][h][3] for h in range(t-24, t)) >= 1e6 for k in ("spot", "perp")):
            continue
        yield t, previous
        next_signal = t+HOLD


def settle(data, gaps, signal):
    start = signal+1
    end = start+HOLD
    spot, perp, mark, rates = [data[k] for k in ("spot", "perp", "mark", "funding")]
    for h in range(start, end+1):
        if h not in spot or h not in perp or h not in mark or h in gaps:
            return dict(incomplete=date(h))
    s0, p0 = spot[start][0], perp[start][0]
    s1, p1 = spot[end][0], perp[end][0]
    qty = CAPITAL/3/s0
    basis = qty*((s1-s0)-(p1-p0))
    fee = qty*(.001*(s0+s1)+.0006*(p0+p1))
    slip = qty*.001*(s0+s1+p0+p1)
    entry = qty*(.002*s0+.0016*p0)
    funding = 0.
    minimum = CAPITAL
    payments = 0
    for h in range(start, end+1):
        if h > start and h in rates:
            funding += qty*mark[h-1][2]*rates[h][1]
            payments += 1
        high = mark[h][1] if h < end else mark[h][0]
        minimum = min(minimum, CAPITAL*2/3+funding+qty*(p0-1.01*high))
    return dict(funding=funding, basis=basis, fee=fee, slip=slip, carry=CARRY, payments=payments,
                normal=minimum-entry, stress=minimum-2*entry,
                net=(funding+basis-fee-slip-CARRY)/CAPITAL,
                doubled=(funding+basis-2*(fee+slip)-CARRY)/CAPITAL)


def evaluate(symbol, data):
    pause = SLP_PAUSE if symbol == "SLPUSDT" else range(0)
    if pause:
        for h in pause:
            data["perp"].pop(h, None)
    stop = min(LIMIT-1, *(max(data[k]) for k in ("spot", "perp", "mark")))
    gaps = funding_gaps(data["funding"], LIMIT-1)
    active = [h for h in range(-24, stop+1) if h not in pause]
    missing = {k: sum(h not in data[k] for h in active) for k in ("spot", "perp", "mark")}
    missing["funding"] = sum(h in gaps for h in active)
    deals = [dict(symbol=symbol, signal=date(t), past=rate, **settle(data, gaps, t))
             for t, rate in candidates(data, gaps)]
    stats = dict(end=date(stop), last={k: date(max(v)) for k, v in data.items()},
                 missing=missing, signals=len(deals), pausedHours=len(pause))
    return stats, deals


def interval(deals, field):
    sums, sizes = np.zeros(24), np.zeros(24)
    for d in deals:
        i = (int(d["signal"][:4])-2024)*12+int(d["signal"][5:7])-1
        sums[i] += d[field]
        sizes[i] += 1
    idx = np.random.default_rng(1201).integers(24, size=(10000, 24))
    weights = sizes[idx].sum(axis=1)
    valid = weights > 0
    return np.quantile(sums[idx].sum(axis=1)[valid]/weights[valid], [.05, .95]).tolist()


def summarize(stats, deals):
    finished = [d for d in deals if "incomplete" not in d]
    if not finished:
        return dict(advance=False, complete=0)
    years = Counter(d["signal"][:4] for d in finished)
    markets = Counter(d["symbol"] for d in finished)
    issues = sum(any(s["missing"].values()) for s in stats.values())
    results = {}
    for field, margin in [("net", "normal"), ("doubled", "stress")]:
        returns = sorted(d[field] for d in finished)
        cut = ceil(len(returns)*.05)
        results[field] = dict(mean=mean(returns), median=median(returns), ci=interval(finished, field),
                              wins=sum(r > 0 for r in returns), minimumReserve=min(d[margin] for d in finished),
                              breaches=sum(d[margin] <= 0 for d in finished),
                              annual={y: mean(d[field] for d in finished if d["signal"].startswith(y)) for y in years},
                              withoutBest=mean(returns[:-cut]) if len(returns) > cut else None)
    stress = results["doubled"]
    gates = dict(count=len(finished) >= 100, breadth=len(markets) >= 10,
                 annualCount=min(years["2024"], years["2025"]) >= 20,
                 complete=len(deals) == len(finished), contiguous=issues == 0,
                 margin=stress["breaches"] == 0,
                 annualProfit=len(years) == 2 and min(stress["annual"].values()) > 0,
                 median=stress["median"] > 0, interval=stress["ci"][0] > 0)
    return dict(advance=all(gates.values()), gates=gates, complete=len(finished), years=years, markets=markets,
                components={k: mean(d[k] for d in finished) for k in ("funding", "basis", "fee", "slip", "carry")},
                **results)


def diagnostic(deals):
    finished = [d for d in deals if "incomplete" not in d]
    feasible = [d for d in finished if d["stress"] > 0]
    return dict(signals=len(deals), byMonth=Counter(d["signal"][:7] for d in finished),
                positiveReserve=len(feasible),
                positiveReserveOnly={field: mean(d[field] for d in feasible) if feasible else None
                                     for field in ("net", "doubled")})


if __name__ == "__main__":
    cohort = json.loads((ROOT/"universe.json").read_bytes())
    checks = json.loads((ROOT/"gaps.json").read_bytes())
    stats, deals, raw, initial = {}, [], {}, []
    for symbol, calendar in cohort["selected"].items():
        data, digest = load(symbol, calendar)
        raw[symbol], trades = evaluate(symbol, data)
        initial.extend(trades)
        repair = checks.get(symbol, {}).get("bar")
        applied = bool(repair and SLOT not in data["perp"])
        if applied:
            data["perp"][SLOT] = repair
        stats[symbol], trades = evaluate(symbol, data)
        stats[symbol].update(sha256=digest, archived=sum(map(len, calendar.values())), repaired=applied)
        deals.extend(trades)
    report = dict(summary=summarize(stats, deals), universe=cohort["ordered"], skipped=cohort["skipped"],
                  coverage=stats, deals=deals, checks=checks, original=summarize(raw, initial),
                  diagnostic=diagnostic(deals), unchangedDeals=initial == deals,
                  originalIncomplete=[d for d in initial if "incomplete" in d])
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(report["summary"])
