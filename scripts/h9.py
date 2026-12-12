"""H9 spot sell-pressure test. Hour indices are relative to START."""
from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil, isfinite, sqrt
from pathlib import Path
from random import Random
from statistics import mean, median, stdev
import sys
from typing import NamedTuple

from h9_data import ASSETS, END, FIRST, HOUR, START

HOURS = (END-START)//HOUR
WEEK = 168
BASE = (.015, 3, .55, 6)
SETTINGS = [BASE] + [BASE[:i]+(v,)+BASE[i+1:]
                     for i, values in enumerate(((.01, .02), (2, 4), (.50, .60), (3, 12)))
                     for v in values]


class Bar(NamedTuple):
    opening: float
    change: float
    quote: float
    sell: float


class Event(NamedTuple):
    hour: int
    asset: str
    lag: float
    ratio: float
    sell: float
    typical: float


def parse(row, expected):
    t, o, h, low, close, _, end, volume, count, _, taker, _ = row
    o, h, low, close, volume, taker = map(float, (o, h, low, close, volume, taker))
    if (t != expected or end != t+HOUR-1 or count <= 0 or
            not 0 < low <= min(o, close) <= max(o, close) <= h < float("inf") or
            not (isfinite(volume) and volume > 0 and 0 <= taker <= volume)):
        raise ValueError(f"Invalid Binance bar at {expected}, got {t}")
    return Bar(o, close/o-1, volume, 1-taker/volume)


def load(root):
    data, hashes = {}, {}
    for asset in ASSETS:
        raw = (root/f"{asset}.json").read_bytes()
        hashes[asset] = sha256(raw).hexdigest()
        data[asset] = [parse(row, t) for row, t in zip(json.loads(raw)["rows"],
                       range(FIRST, END+1, HOUR), strict=True)]
    return data, hashes


def events(data):
    for i in range(WEEK, len(data[ASSETS[0]])-2):
        for a, series in data.items():
            bar = series[i]
            if bar.change >= 0 or bar.sell < .5:
                continue
            lag = median(rows[i].change for b, rows in data.items() if a != b)-bar.change
            if lag < .01:
                continue
            normal = median(r.quote for r in series[i-WEEK:i])
            yield Event(i-WEEK+2, a, lag, bar.quote/normal, bar.sell, normal)


def select(candidates, settings, hours=HOURS):
    lag, ratio, sell, duration = settings
    chosen = []
    for e in sorted(candidates, key=lambda x: (x.hour, -x.lag, x.asset)):
        if e.lag < lag or e.ratio < ratio or e.sell < sell or e.hour+duration > hours:
            continue
        if not chosen or chosen[-1].hour+duration <= e.hour:
            chosen.append(e)
    return chosen


def shuffle(chosen, duration, seed, hours=HOURS):
    # A bijection between increasing samples and starts separated by at least duration.
    latest = hours-duration-(len(chosen)-1)*(duration-1)
    starts = sorted(Random(seed).sample(range(2, latest+1), len(chosen)))
    return [e._replace(hour=t+i*(duration-1)) for i, (t, e) in enumerate(zip(starts, chosen))]


def simulate(data, chosen, duration, cost, control="signal"):
    equity = 1000.
    changes = [0.]*(HOURS//24)
    gains, returns = [], []
    turnover = 0.
    for e in chosen:
        if control == "hold":
            basket = ASSETS
        elif control == "others":
            basket = [a for a in ASSETS if a != e.asset]
        else:
            basket = [e.asset]
        start, finish = e.hour, e.hour+duration
        budget = equity if control == "hold" else equity*.5
        net = budget/(1+cost)
        legs = [(data[a], net/len(basket)/data[a][WEEK+start].opening) for a in basket]
        previous = budget
        for boundary in range((start//24+1)*24, finish, 24):
            value = sum(q*series[WEEK+boundary].opening for series, q in legs)
            changes[boundary//24-1] += value-previous
            previous = value
        gross = sum(q*series[WEEK+finish].opening for series, q in legs)
        turnover += net+gross
        received = gross*(1-cost)
        changes[(finish-1)//24] += received-previous
        gains.append(received-budget)
        returns.append(gains[-1]/budget)
        equity += gains[-1]
    value = peak = 1000.
    daily = []
    dd = 0.
    for delta in changes:
        daily.append(delta/value)
        value += delta
        peak = max(peak, value)
        dd = max(dd, 1-value/peak)
    if abs(value-equity) > 1e-7:
        raise ValueError("daily and trade P&L disagree")
    sigma = stdev(daily)
    top = sum(sorted(gains, reverse=True)[:ceil(len(gains)*.05)])
    return dict(total=equity/1000-1, avg=mean(daily), dd=dd, count=len(gains),
                sharpe=mean(daily)*sqrt(365)/sigma if sigma else None,
                costs=turnover*cost, turnover=turnover, top=top, positive=sum(g for g in gains if g>0),
                without=sum(gains)-top, daily=daily, trades=returns)


def interval(series):
    weeks = defaultdict(list)
    for i, v in enumerate(series):
        week = datetime.fromtimestamp(START/1000+i*86400, timezone.utc).isocalendar()[:2]
        weeks[week].append(v)
    blocks = [(sum(v), len(v)) for v in weeks.values()]
    rng = Random(20261212)
    draws = []
    for _ in range(10000):
        sample = rng.choices(blocks, k=len(blocks))
        draws.append(sum(v for v, _ in sample)/sum(n for _, n in sample))
    draws.sort()
    return [mean(series), draws[499], draws[9499]]


def evaluate(data, schedules, cost):
    variants = [dict(settings=s, **simulate(data, rows, s[-1], cost))
                for s, rows in zip(SETTINGS, schedules, strict=True)]
    base = variants[0]
    chosen = schedules[0]
    hold = simulate(data, [Event(0, "", 0, 0, 0, 0)], HOURS, cost, "hold")
    others = simulate(data, chosen, BASE[-1], cost, "others")
    random = sorted([dict(seed=i, **simulate(data, shuffle(chosen, BASE[-1], i), BASE[-1], cost))
                     for i in range(1, 201)], key=lambda r: r["total"])
    middle = random[99]
    intervals = {"cash": interval(base["daily"])}
    for label, ctrl in [("hold", hold), ("others", others), ("random", middle)]:
        intervals[label] = interval([a-b for a, b in zip(base["daily"], ctrl["daily"], strict=True)])
    s, h = base["sharpe"], hold["sharpe"]
    p95 = random[189]["total"]
    checks = dict(positive=base["avg"] > 0 and base["total"] > 0,
                  beatsCash=intervals["cash"][1] > 0, beatsOthers=intervals["others"][1] > 0,
                  risk=s is not None and h is not None and
                  (s >= h or (s >= h-.1 and base["dd"] <= hold["dd"]*2/3)),
                  random=base["total"] > p95, activity=base["count"] >= 100,
                  stable=all(r["avg"] > 0 for r in variants[1:]))
    liquidity = {}
    if chosen:
        cutoff = median(e.typical for e in chosen)
        liquidity["cutoff"] = cutoff
        for high in (False, True):
            sample = [r for e, r in zip(chosen, base["trades"], strict=True) if (e.typical >= cutoff) == high]
            liquidity["high" if high else "low"] = dict(count=len(sample), mean=mean(sample) if sample else None)
    for row in variants+[hold, others, middle]:
        del row["daily"], row["trades"]
    return dict(variants=variants, hold=hold, others=others, median=middle, p95=p95,
                better=sum(r["total"] > base["total"] for r in random),
                intervals=intervals, checks=checks, liquidity=liquidity)


if __name__ == "__main__":
    inputs, digests = load(Path(sys.argv[1]))
    candidates = list(events(inputs))
    schedules = [select(candidates, s) for s in SETTINGS]
    result = dict(sha256=digests, entries=[e._asdict() for e in schedules[0]],
                  normal=evaluate(inputs, schedules, .0015), stress=evaluate(inputs, schedules, .003),
                  slippage=evaluate(inputs, schedules, .0035))
    result["go"] = all(result["stress"]["checks"].values())
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(result["stress"]["checks"])
