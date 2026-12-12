"""H8 walk-forward cointegration screen. Timestamps are UTC milliseconds."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
from itertools import combinations
import json
from math import ceil, log, sqrt
from pathlib import Path
from random import Random
import sys

import numpy as np
from statsmodels.tsa.stattools import coint
from h7 import validate
from h8_data import ASSETS, FIRST, START, END, DAY, STEP, ROUTES

WINDOW = 14*DAY
SETTINGS = [(90, 2), (60, 2), (120, 2), (90, 1.5), (90, 2.5)]


def load(root, first=FIRST, end=END):
    data, hashes, short = {}, {}, {}
    for asset in ASSETS:
        item = {}
        for name in ROUTES:
            path = root/f"{asset}-{name}.json"
            raw = path.read_bytes()
            hashes[path.name] = sha256(raw).hexdigest()
            series = json.loads(raw)
            if name == "spot":
                short[asset] = series["shortened"]
            item[name] = series["rows"]
        for name in ("perp", "spot", "mark"):
            item[name], rates = validate(item[name], item["rates"], first, end)
        item["rates"] = rates
        data[asset] = item
    return data, hashes, short


def fit(data, start, length):
    history = {a: np.log([d["perp"][t][3] for t in range(start-length*DAY, start, STEP)])
               for a, d in data.items()}
    fits = {}
    for y, x in combinations(sorted(history), 2):
        left, right = history[y], history[x]
        b, a = np.polyfit(right, left, 1)
        p = coint(left, right, trend="c", maxlag=1, autolag=None)[1]
        sigma = np.std(left-a-b*right, ddof=1)
        fits[y, x] = dict(p=float(p), a=float(a), b=float(b), sigma=float(sigma))
    return fits


def eligible(fits):
    return sorted((row["p"], pair) for pair, row in fits.items()
                  if .25 <= row["b"] <= 4 and row["p"] < .05 and row["sigma"] > 0)


def schedule(data, models, threshold):
    trades = []
    for start, fits in models.items():
        candidates = eligible(fits)
        if not candidates:
            continue
        _, (y, x) = candidates[0]
        model = fits[y, x]
        b = model["b"]
        side = 0
        for t in range(start, start+WINDOW, STEP):
            z = (log(data[y]["perp"][t][3])-model["a"]-b*log(data[x]["perp"][t][3]))/model["sigma"]
            boundary = t+STEP == start+WINDOW
            if side and (side*z >= 0 or boundary):
                trades.append((start, entry, t+STEP, y, x, b, side))
                side = 0
            elif not side and not boundary and abs(z) >= threshold:
                entry, side = t+STEP, -1 if z > 0 else 1
    return trades


def shuffle(trades, seed):
    rng = Random(seed)
    groups = defaultdict(list)
    for trade in trades:
        groups[trade[0]].append(trade)
    result = []
    for start, rows in groups.items():
        free = (WINDOW-sum(r[2]-r[1] for r in rows))//STEP
        gaps = [0]*(len(rows)+1)
        for _ in range(free):
            gaps[rng.randrange(len(gaps))] += 1
        cursor = start
        for gap, (_, a, b, y, x, beta, _) in zip(gaps, rows):
            entry = cursor+gap*STEP
            cursor = entry+b-a
            result.append((start, entry, cursor, y, x, beta, rng.choice([-1, 1])))
    return result


def metrics(path):
    daily = path[1:]/path[:-1]-1
    sigma = daily.std(ddof=1)
    return dict(total=float(path[-1]/path[0]-1), daily=daily.tolist(), avg=float(daily.mean()),
                sharpe=float(daily.mean()*sqrt(365)/sigma) if sigma else None,
                drawdown=float((1-path/np.maximum.accumulate(path)).max()))


def replay(data, trades, scale, start=START, end=END):
    path = np.zeros((end-start)//DAY+1)
    path[0] = 1000
    cash = reserve = 1000.
    funding = turnover = 0.
    closed = []
    cost = .001*scale
    for _, entry, exit_time, y, x, beta, side in trades:
        legs = []
        for asset, weight in ((y, side), (x, -side*beta)):
            d = data[asset]
            price = d["perp"][entry][0]
            qty = cash*.5*weight/(1+beta)/price
            legs.append((d, qty, price))
        current = cash
        for t in range(entry, exit_time, STEP):
            v = t+STEP
            delta = 0.
            worst = current
            for d, qty, price in legs:
                opening = d["perp"][t][0]
                closing = d["perp"][v][0]
                volume = abs(qty)*((price if t == entry else 0)+(closing if v == exit_time else 0))
                turnover += volume
                mark = d["mark"][t]
                extreme = mark[2 if qty > 0 else 1]
                worst += qty*(extreme-opening)-abs(qty)*extreme*.01-volume*cost
                carry = -qty*mark[3]*d["rates"].get(v, 0)
                funding += carry
                delta += qty*(closing-opening)+carry-volume*cost
            current += delta
            reserve = min(reserve, worst, current-sum(abs(q)*d["mark"][t][3]*.01 for d, q, _ in legs))
            if current <= 0:
                raise ValueError("depleted collateral")
            path[(t-start)//DAY+1] += delta
        closed.append(current-cash)
        cash = current
    top = sum(sorted(closed, reverse=True)[:ceil(.05*len(closed))])
    return dict(**metrics(path.cumsum()), count=len(closed), active=len({t[0] for t in trades}),
                turnover=turnover, costs=turnover*cost, funding=funding, reserve=reserve,
                top=top, positive=sum(p for p in closed if p > 0), without=sum(closed)-top)


def hold(data, scale, start=START, end=END):
    cost = .0015*scale
    value = 1000/(1+cost)
    path = [1000.]
    for t in range(start+DAY, end+1, DAY):
        path.append(value*np.mean([d["spot"][t][0]/d["spot"][start][0] for d in data.values()]))
    turnover = value+path[-1]
    path[-1] *= 1-cost
    return dict(**metrics(np.array(path)), turnover=float(turnover), costs=float(turnover*cost))


def interval(values, start=START):
    blocks = defaultdict(list)
    for i, value in enumerate(values):
        week = datetime.fromtimestamp((start+i*DAY)/1000, timezone.utc).isocalendar()[:2]
        blocks[week].append(value)
    pieces = [(sum(v), len(v)) for v in blocks.values()]
    rng = Random(20261212)
    results = []
    for _ in range(10000):
        draw = rng.choices(pieces, k=len(pieces))
        results.append(sum(v for v, n in draw)/sum(n for v, n in draw))
    results.sort()
    return [sum(values)/len(values), results[499], results[9499]]


def evaluate(data, schedules, scale, start=START, end=END, randomize=shuffle):
    variants = [dict(length=l, threshold=z, **replay(data, trades, scale, start, end))
                for (l, z), trades in zip(SETTINGS, schedules)]
    base = variants[0]
    spot = hold(data, scale, start, end)
    random = sorted([dict(seed=i, **replay(data, randomize(schedules[0], i), scale, start, end)) for i in range(1, 201)],
                    key=lambda row: row["total"])
    median = random[99]
    intervals = {"cash": interval(base["daily"], start)}
    for name, ctrl in [("spot", spot), ("median", median)]:
        intervals[name] = interval([a-b for a, b in zip(base["daily"], ctrl["daily"], strict=True)], start)
    s, h = base["sharpe"], spot["sharpe"]
    checks = dict(positive=base["avg"] > 0 and base["total"] > 0,
                  beatsCash=intervals["cash"][1] > 0,
                  risk=s is not None and h is not None and
                  (s >= h or (s >= h-.1 and base["drawdown"] <= spot["drawdown"]*2/3)),
                  random=base["total"] > random[189]["total"],
                  activity=base["count"] >= 100 or base["active"] >= 36,
                  stable=all(r["avg"] > 0 for r in variants[1:]), reserve=base["reserve"] > 0)
    for row in variants+[spot, median]:
        del row["daily"]
    return dict(variants=variants, spot=spot, median=median, p95=random[189]["total"],
                better=sum(row["total"] > base["total"] for row in random),
                intervals=intervals, checks=checks)


def diagnostics(models):
    result = []
    for t, fits in models.items():
        candidates = eligible(fits)
        row = dict(start=datetime.fromtimestamp(t/1000, timezone.utc).date().isoformat(),
                   passed=len(candidates), bonferroni=sum(p < .05/15 for p, _ in candidates))
        if candidates:
            p, pair = candidates[0]
            row.update(pair="/".join(pair), **fits[pair])
            if t+WINDOW in models:
                row["nextP"] = models[t+WINDOW][pair]["p"]
        result.append(row)
    return result


if __name__ == "__main__":
    inputs, hashes, shortened = load(Path(sys.argv[1]))
    models = {l: {t: fit(inputs, t, l) for t in range(START, END, WINDOW)} for l in (60, 90, 120)}
    schedules = [schedule(inputs, models[l], z) for l, z in SETTINGS]
    result = dict(sha256=hashes, shortened=shortened, windows=diagnostics(models[90]),
                  trades=schedules[0], normal=evaluate(inputs, schedules, 1), stress=evaluate(inputs, schedules, 2))
    result["go"] = all(result["stress"]["checks"].values())
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(result["stress"]["checks"])
