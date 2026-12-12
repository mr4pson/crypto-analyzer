"""Post-test diagnostics only. Never replace the preregistered reports."""
from collections import defaultdict
from datetime import datetime, timezone
from itertools import combinations
from math import isclose, prod, sqrt
from pathlib import Path
from random import Random
from statistics import mean, stdev
import hashlib
import json
import sys

import numpy as np
from statsmodels.tsa.adfvalues import mackinnonp
from statsmodels.tsa.stattools import adfuller

DAY = 86400000
STEP = DAY//6
WEEK = 7*DAY
START = 1625097600000
END = START+78*WEEK


def read(path):
    return json.loads(path.read_bytes())


def check(actual, expected):
    if not isclose(actual, expected, abs_tol=1e-9, rel_tol=1e-9):
        raise ValueError(f"Mismatch {actual} vs {expected}")


def returns(values):
    high, dd, last = 1000, 0, 1000
    changes = []
    for value in values:
        high = max(high, value)
        dd = max(dd, 1-value/high)
        changes.append(value/last-1)
        last = value
    return dict(total=last/1000-1, drawdown=dd, sharpe=mean(changes)*sqrt(365)/stdev(changes)
                if stdev(changes) else None)


def crosscheck(root):
    result = {}
    for mode, scale in [("normal", 1), ("stress", 2)]:
        for n in (1, 2, 5):
            report = read(root/f"audit-h{n}.json")[mode]
            for row in report["variants"]+list(report["controls"].values()):
                metrics = returns([x["equity"] for x in row["equity"]])
                check(metrics["total"], row["totalReturn"])
                check(metrics["drawdown"], row["maxDrawdown"])
                if row["sharpe"] is not None:
                    check(metrics["sharpe"], row["sharpe"])
                if "fees" in row:
                    check(row["fees"], row["turnover"]*.001*scale)
            base = report["variants"][0]
            result[f"h{n}-{mode}"] = dict(total=base["totalReturn"], fills=base["fills"],
                                          cost=base["fees"]+base["slippageCost"])
        rare = read(root/"audit-h4b.json")[mode]["rare"]
        for t in rare["trades"]:
            check(t["net"], t["funding"]+t["basis"]-t["fees"]-t["slippage"])
        relative = prod((1+t["net"])/1.03**(t["days"]/365) for t in rare["trades"])-1
        check(relative, rare["vsCash"]["3%"])
        result["h4-"+mode] = relative
        six = read(root/"audit-h6.json")[mode]
        for row in [six["base"], six["actual"], *six["neighbors"]]:
            check(prod(1+r for r in row["daily"])-1, row["net"]/1000)
            check(row["turnover"]*.0015*scale, row["costs"])
        result["h6-"+mode] = six["base"]["total"]
        for asset, data in read(root/"audit-h7.json")["markets"].items():
            row = data[mode]["primary"]
            check(mean(q["spread"]+q["funding"]-q["execution"]-q["capital"]
                       for q in row["quarters"]), row["net"])
            result["h7-"+asset+"-"+mode] = row["net"]
    for symbol, r in read(root/"audit-h3.json")["bySymbol"].items():
        p = r["primary"]
        check(p["makerMeanBps"]-p["takerMeanBps"], p["deltaMeanBps"])
        check(p["paired"]+sum(p["invalid"].values()), p["attempts"])
        result["h3-"+symbol] = p["deltaMeanBps"]
    nine = read(root/"audit-h9.json")
    spot = {p.stem: read(p)["rows"] for p in (root/"h9").glob("*.json")}
    for mode, cost in [("normal", .0015), ("stress", .003), ("slippage", .0035)]:
        factors = []
        for event in nine["entries"]:
            i = event["hour"]+168
            candles = spot[event["asset"]]
            factors.append(.5+.5*float(candles[i+6][1])/float(candles[i][1])*(1-cost)/(1+cost))
        check(prod(factors)-1, nine[mode]["variants"][0]["total"])
        result["h9-"+mode] = prod(factors)-1
    return result


def h5_costs(root):
    """Recompute H5 and its fixed control without order rounding, from the same monthly targets."""
    tape = read(root/"h5-coinbase.json")
    report = read(root/"audit-h5.json")
    prices = [{bar[0]*1000: bar for bar in tape[a]["candles"]} for a in ("BTC-USD", "ETH-USD")]

    def run(fee, slip, fixed):
        cash, units = 1000., np.zeros(2)
        for target in report["exposure"]:
            opening = np.array([p[target["openTime"]][3] for p in prices])
            gross = .6 if fixed else target["gross"]
            trades = (cash+units @ opening)*gross/2-units*opening
            sales = np.maximum(-trades, 0)
            cash += sales.sum()*(1-slip)*(1-fee)
            buys = np.maximum(trades, 0)
            required = buys.sum()*(1+slip)*(1+fee)
            if required > cash:
                buys *= cash/required
            cash -= buys.sum()*(1+slip)*(1+fee)
            units += (buys-sales)/opening
        return float((cash+units @ [p[max(p)][4] for p in prices])/1000-1)

    scenarios = {}
    for fee, slip in [(10, 5), (20, 10), (40, 5), (60, 5)]:
        scenarios[f"{fee}+{slip}"] = [run(fee/10000, slip/10000, fixed) for fixed in (False, True)]
    for key, mode in [("10+5", "normal"), ("20+10", "stress")]:
        for value, ref in zip(scenarios[key], [report[mode]["variants"][0], report[mode]["controls"]["fixed60"]]):
            if abs(value-ref["totalReturn"]) > 1e-6:
                raise ValueError("H5 ledger discrepancy")
    return scenarios


def load_h8(root, report):
    data = defaultdict(dict)
    for name, digest in report["sha256"].items():
        raw = (root/"h8"/name).read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError(name)
        asset, kind = Path(name).stem.split("-")
        data[asset][kind] = {int(t): v for t, v in json.loads(raw)["rows"].items()}
    return data


def selection(data, report):
    """OLS via least squares and ADF without a constant on residuals."""
    orders = []
    level_rejections = diff_rejections = 0
    for start, recorded in zip(range(START, END, 2*WEEK), report["windows"], strict=True):
        prices = {a: np.log([d["perp"][t][3] for t in range(start-90*DAY, start, STEP)])
                  for a, d in data.items()}
        candidates = []
        for y, x in combinations(sorted(data), 2):
            design = np.column_stack((np.ones(len(prices[x])), prices[x]))
            a, b = np.linalg.lstsq(design, prices[y], rcond=None)[0]
            errors = prices[y]-design @ [a, b]
            stat = adfuller(errors, maxlag=1, regression="n", autolag=None)[0]
            p = mackinnonp(stat, regression="c", N=2)
            if .25 <= b <= 4 and p < .05:
                candidates.append((p, y, x, a, b, np.std(errors, ddof=1)))
        check(len(candidates), recorded["passed"])
        if not candidates:
            continue
        p, y, x, a, b, sigma = min(candidates)
        if y+"/"+x != recorded["pair"]:
            raise ValueError("different pair")
        for name, value in dict(p=p, a=a, b=b, sigma=sigma).items():
            check(value, recorded[name])
        for symbol in (x, y):
            level_rejections += int(adfuller(prices[symbol], maxlag=1, autolag=None)[1] < .05)
            diff_rejections += int(adfuller(np.diff(prices[symbol]), maxlag=1, autolag=None)[1] < .05)
        position = None
        for t in range(start+STEP, start+2*WEEK+1, STEP):
            residual = np.log(data[y]["perp"][t-STEP][3])-a-b*np.log(data[x]["perp"][t-STEP][3])
            if position is None:
                if abs(residual) >= 2*sigma and t < start+2*WEEK:
                    position = (t, -1 if residual > 0 else 1)
            elif position[1]*residual >= 0 or t == start+2*WEEK:
                orders.append([start, position[0], t, y, x, float(b), position[1]])
                position = None
    for actual, expected in zip(orders, report["trades"], strict=True):
        if actual[:5] != expected[:5] or actual[6] != expected[6]:
            raise ValueError("different trade")
        check(actual[5], expected[5])
    return dict(orders=len(orders), levelRejections=level_rejections, differenceRejections=diff_rejections)


def ledger(data, orders, minutes, bps=20, delay=0, raw=False, no_funding=False):
    """Value each pair directly from entry, using a separate daily settlement ledger."""
    equity = 1000
    path = [None]*((END-START)//DAY)
    cursor = START
    deals = []
    for _, s, e, y, x, beta, side in orders:
        while cursor+DAY <= s:
            cursor += DAY
            path[(cursor-START)//DAY-1] = equity
        legs = []
        for asset, weight in ((y, side), (x, -side*beta)):
            d = data[asset]
            def price(t):
                if delay:
                    return minutes[f"{asset}/{t}"]["opens"][delay]
                return d["perp"][t][0]
            opened, closed = price(s), price(e)
            qty = equity*.5*weight/(1+beta)/opened
            carry = []
            if not no_funding:
                # Use literal timestamps only for the separate clock sensitivity.
                for stamp, rate in d["rates"].items():
                    slot = round(stamp/(2*STEP))*2*STEP
                    t = stamp if raw else slot
                    if s+delay*60000 < t <= e+delay*60000:
                        carry.append((slot, -qty*d["mark"][slot-STEP][3]*rate))
            legs.append((d, qty, opened, closed, carry))
        def value(t):
            change = turn = funding = 0.
            for d, qty, opened, closed, carry in legs:
                mark = closed if t == e else d["perp"][t][0]
                change += qty*(mark-opened)
                turn += abs(qty)*(opened+(closed if t == e else 0))
                funding += sum(v for stamp, v in carry if stamp <= t)
            return dict(price=change, turnover=turn, funding=funding, net=change+funding-turn*bps/10000)
        while cursor+DAY <= e:
            cursor += DAY
            path[(cursor-START)//DAY-1] = equity+value(cursor)["net"]
        pnl = value(e)
        equity += pnl["net"]
        deals.append(dict(pair=y+"/"+x, entry=datetime.fromtimestamp(s/1000, timezone.utc).isoformat(),
                          hours=(e-s)//3600000, **pnl))
    while cursor < END:
        cursor += DAY
        path[(cursor-START)//DAY-1] = equity
    return dict(**returns(path), turnover=sum(r["turnover"] for r in deals),
                funding=sum(r["funding"] for r in deals), deals=deals)


def alternative_random(data, trades):
    # Uniform placement, preserving durations and order. Compare with the original multinomial gaps.
    groups = defaultdict(list)
    for row in trades:
        groups[row[0]].append(row)
    samples = []
    for seed in range(1, 201):
        rng = Random(seed)
        placed = []
        for start, rows in groups.items():
            free = (2*WEEK-sum(t[2]-t[1] for t in rows))//STEP
            offsets = sorted(rng.sample(range(free+len(rows)), len(rows)))
            cursor = start
            for i, (_, s, e, y, x, b, _) in enumerate(rows):
                t = cursor+(offsets[i]-i)*STEP
                placed.append((start, t, t+e-s, y, x, b, rng.choice([-1, 1])))
                cursor += e-s
        samples.append(ledger(data, placed, {})["total"])
    return sorted(samples)


def h8(root):
    report = read(root/"audit-h8.json")
    data = load_h8(root, report)
    trades = report["trades"]
    minutes = read(root/"audit-minutes.json")
    for _, s, e, y, x, *_ in trades:
        for a in (y, x):
            for t in (s, e):
                check(minutes[f"{a}/{t}"]["opens"][0], data[a]["perp"][t][0])
    result = selection(data, report)
    for mode, bps in [("normal", 10), ("stress", 20)]:
        saved = report[mode]["variants"][0]
        actual = ledger(data, trades, minutes, bps)
        for k in ["total", "drawdown", "sharpe", "funding", "turnover"]:
            check(actual[k], saved[k])
        check(actual["turnover"]*bps/10000, saved["costs"])
        best = max(range(len(trades)), key=lambda i: actual["deals"][i]["net"])
        actual["best"] = best
        actual["omitBestResized"] = ledger(data, trades[:best]+trades[best+1:], minutes, bps)["total"]
        actual["noFunding"] = ledger(data, trades, minutes, bps, no_funding=True)["total"]
        actual["rawClock"] = ledger(data, trades, minutes, bps, raw=True)["total"]
        actual["delayMinutes"] = {str(m): ledger(data, trades, minutes, bps, delay=m)["total"] for m in (1, 5)}
        result[mode] = actual
    result["costBps"] = {str(b): ledger(data, trades, minutes, b)["total"] for b in (0, 4, 5, 10, 15, 20, 30, 40, 50)}
    lo, hi = 0., 100.
    for _ in range(18):
        mid = (lo+hi)/2
        if ledger(data, trades, minutes, mid)["total"] > 0:
            lo = mid
        else:
            hi = mid
    result["breakEvenBps"] = (lo+hi)/2
    random = alternative_random(data, trades)
    result["uniform"] = dict(p95=random[189], better=sum(v > result["stress"]["total"] for v in random))
    result["byPairOmission"] = {pair: ledger(data, [t for t in trades if "/".join(t[3:5]) != pair], minutes)["total"]
                                for pair in sorted({"/".join(t[3:5]) for t in trades})}
    return result


if __name__ == "__main__":
    root = Path(sys.argv[1])
    checks = crosscheck(root)
    details = h8(root)
    output = dict(checks=checks, h5Costs=h5_costs(root), h8=details, inputs={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(root.glob("audit-*.json")) if p.stem in
                  {f"audit-h{i}" for i in range(1, 10)} | {"audit-h4b", "audit-minutes"}})
    Path(sys.argv[2]).write_text(json.dumps(output, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print("Checked all reports and", details["orders"], "H8 trades")
