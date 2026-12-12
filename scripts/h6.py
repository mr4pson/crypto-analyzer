"""H6 continuous long/short replay. All boundaries are UTC milliseconds."""
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import json
from math import ceil, sqrt, isfinite
from pathlib import Path
from random import Random
from statistics import mean, stdev
import sys

DAY = 86400000
STEP = DAY // 6
JAN = 1672531200000
START = JAN + 36 * DAY
END = START + 224 * DAY
ASSETS = sorted("BTC ETH BNB XRP DOGE ADA".split())


def load(folder):
    data, hashes = {}, {}
    for asset in ASSETS:
        raw = (folder / (asset + ".json")).read_bytes()
        hashes[asset] = hashlib.sha256(raw).hexdigest()
        item = json.loads(raw)
        for name, step in (("spot", DAY), ("swap", STEP)):
            bars = {int(t): row for t, row in item[name].items()}
            if sorted(bars) != list(range(JAN, END + step, step)):
                raise ValueError(f"{asset} {name} incomplete")
            for o, h, low, c in bars.values():
                if not 0 < low <= min(o, c) <= max(o, c) <= h < float("inf"):
                    raise ValueError(f"{asset} {name} invalid price")
            item[name] = bars
        rates, late = {}, set()
        for stamp, rate in item["rates"].items():
            t = int(stamp)
            slot = t // (2*STEP) * (2*STEP)
            if t-slot > 60000 or slot in rates or not isfinite(rate):
                raise ValueError(f"{asset} invalid settlement timestamp")
            if t > slot:
                late.add(slot)
            rates[slot] = rate
        item["late"] = late
        item["initial"] = rates[START]
        rates = {t: r for t, r in rates.items() if START < t <= END}
        if sorted(rates) != list(range(START + 2*STEP, END+1, 2*STEP)) or not all(map(isfinite, rates.values())):
            raise ValueError(f"{asset} invalid funding grid ({len(rates)})")
        item["rates"] = rates
        data[asset] = item
    return data, hashes


def selection(data, t, length, k, rng):
    def signal(a):
        bars = data[a]["swap"]
        return bars[t-STEP][3] / bars[t-STEP-length*DAY][3], a
    ranked = ASSETS.copy()
    if rng is None:
        ranked.sort(key=signal)
    else:
        rng.shuffle(ranked)
    return {**{a: -1 for a in ranked[:k]}, **{a: 1 for a in ranked[-k:]}}


def metrics(path):
    returns = [b/a-1 for a, b in zip(path, path[1:])]
    peak, drawdown = path[0], 0
    for v in path:
        peak = max(peak, v)
        drawdown = max(drawdown, 1-v/peak)
    sigma = stdev(returns)
    return dict(total=path[-1]/path[0]-1, daily=returns, avg=mean(returns),
                sharpe=mean(returns)*sqrt(365)/sigma if sigma else None, dd=drawdown)


def replay(data, cost, length=20, k=2, seed=None, actual=False):
    rng = Random(seed) if seed is not None else None
    path, trades, buffer = [1000], [], 1000
    turnover = funding = 0
    for t in range(START, END, 7*DAY):
        initial = path[-1]
        legs = []
        for a, side in selection(data, t, length, k, rng).items():
            bars = data[a]["swap"]
            entry = bars[t][0]
            qty = side * initial * 0.25 / k / entry
            legs.append((a, bars, qty, entry))
        carry = {a: 0 for a, *_ in legs}
        for u in range(t, t+7*DAY, STEP):
            v = u+STEP
            value = worst = initial
            for a, bars, q, entry in legs:
                price = bars[v][0]
                adverse = bars[u][2 if q > 0 else 1]
                fee = abs(q)*entry*cost
                worst += q*(adverse-entry) + carry[a] - fee - abs(q)*adverse*.01
                if actual and u in data[a]["late"]:
                    rate = data[a]["initial"] if u == START else data[a]["rates"][u]
                    carry[a] -= q*bars[u][0]*rate
                if not actual or v not in data[a]["late"]:
                    carry[a] -= q*price*data[a]["rates"].get(v, 0)
                if v == t+7*DAY:
                    turnover += abs(q)*(entry+price)
                    fee += abs(q)*price*cost
                    funding += carry[a]
                pnl = q*(price-entry) + carry[a] - fee
                value += pnl
                if v == t+7*DAY:
                    trades.append(pnl)
            buffer = min(buffer, worst, value-sum(abs(q)*bars[v][0]*.01 for _, bars, q, _ in legs))
            if value <= 0:
                raise ValueError("nonpositive equity")
            if v % DAY == 0:
                path.append(value)
    top = sum(sorted(trades, reverse=True)[:ceil(.05*len(trades))])
    return dict(**metrics(path), legs=len(trades), turnover=turnover, costs=turnover*cost,
                funding=funding, buffer=buffer, top=top, positive_pnl=sum(x for x in trades if x > 0), net=sum(trades), without=sum(trades)-top)


def hold(data, cost):
    entry = 1000/(1+cost)/len(ASSETS)
    path = [1000]
    for t in range(START+DAY, END+1, DAY):
        path.append(sum(entry*d["spot"][t][0]/d["spot"][START][0] for d in data.values()))
    gross = path[-1]
    path[-1] *= 1-cost
    turnover = entry*len(ASSETS)+gross
    return dict(**metrics(path), turnover=turnover, costs=turnover*cost)

def interval(series):
    groups = defaultdict(list)
    for i, value in enumerate(series):
        groups[datetime.fromtimestamp((START+i*DAY)/1000, timezone.utc).month].append(value)
    blocks = [(sum(v), len(v)) for v in groups.values()]
    rng = Random(20261212)
    draws = []
    for _ in range(10000):
        sample = rng.choices(blocks, k=len(blocks))
        draws.append(sum(x for x, _ in sample)/sum(n for _, n in sample))
    draws.sort()
    return [mean(series), draws[499], draws[9499]]


def evaluate(data, cost):
    base = replay(data, cost)
    neighbors = [replay(data, cost, lags, k) for lags, k in [(10, 2), (30, 2), (20, 1), (20, 3)]]
    spot = hold(data, cost)
    random = sorted([dict(seed=i, **replay(data, cost, seed=i)) for i in range(1, 201)],
                    key=lambda x: x["total"])
    median = random[99]
    p95 = random[189]["total"]
    intervals = {"cash": interval(base["daily"])}
    for label, ctrl in [("spot", spot), ("median", median)]:
        intervals[label] = interval([a-b for a, b in zip(base["daily"], ctrl["daily"])])
    checks = dict(positive=base["total"] > 0 and base["avg"] > 0,
                  cash=intervals["cash"][1] > 0,
                  risk=base["sharpe"] >= spot["sharpe"] or
                  (base["sharpe"] >= spot["sharpe"]-.1 and base["dd"] <= spot["dd"]*2/3),
                  random=base["total"] > p95, enough=base["legs"] >= 100,
                  stable=all(x["avg"] > 0 for x in neighbors), buffer=base["buffer"] > 0)
    return dict(base=base, spot=spot, median=median, p95=p95, intervals=intervals,
                neighbors=neighbors, checks=checks, actual=replay(data, cost, actual=True),
                permutations=[(x["seed"], x["total"]) for x in random])


if __name__ == "__main__":
    inputs, hashes = load(Path(sys.argv[1]))
    report = dict(hashes=hashes, normal=evaluate(inputs, .0015), stress=evaluate(inputs, .003))
    report["go"] = all(report["stress"]["checks"].values())
    Path(sys.argv[2]).write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf8")
    print(report["stress"]["checks"])
