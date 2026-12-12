"""Preregistered H11f screening on frozen Bybit trades and realized funding."""
from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from math import ceil, log2, sqrt
from pathlib import Path
from random import Random
import sys

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from h7 import START, STEP, SLOT, DAY, validate

SYMBOLS = ("BTCUSDT", "ETHUSDT")
DAYS = 731
N = DAYS*288
SPLIT = 365*24
ROOT = Path("tmp/h11e")
DOCS = Path("docs/research")
BASE = pd.Timestamp("2023-01-01", tz="UTC")


@dataclass(frozen=True)
class Rule:
    delay: int = 10
    hold: int = 4
    oi: float = 2
    drop: float = 1
    volume: float = 2


MAIN = Rule()
GRID = {"main": MAIN}
for field, alternatives in dict(delay=(5, 15), hold=(2, 8), oi=(1.5, 2.5),
                                drop=(.75, 1.25), volume=(1.5, 2.5)).items():
    for value in alternatives:
        GRID[f"{field}={value}"] = replace(MAIN, **{field: value})


def checked(path, digest):
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Changed input "+path.name)
    return path


def features(frame):
    hours = np.arange(0, len(frame), 12)
    volume = pd.Series(frame.volume.to_numpy().reshape(-1, 12).sum(axis=1))
    multiple = volume/volume.shift(1).rolling(168).median()
    oi = frame.oiAtStart.to_numpy()[hours]
    drop = 100*(1-frame.close.to_numpy()[hours+11]/frame.open.to_numpy()[hours])
    return pd.DataFrame(dict(drop=drop[:-1], volume=multiple.iloc[:-1], oi=100*(1-oi[1:]/oi[:-1])))


def schedule(signals, rule, control=False):
    rows = []
    for asset, df in signals.items():
        sale = (df["drop"] >= rule.drop-1e-12) & (df.volume >= rule.volume-1e-12)
        mask = df.oi <= 0 if control else df.oi >= rule.oi-1e-12
        rows.extend((int(i), asset) for i in df.index[sale & mask])
    kept = []
    for row in sorted(rows):
        if not kept or row[0]-kept[-1][0] >= 24:
            kept.append(row)
    return kept


def times(h, rule):
    entry = (h+1)*12+rule.delay//5
    return entry, entry+rule.hold*12


def load():
    old = json.loads((DOCS/"h11e.json").read_bytes())
    h7 = json.loads((DOCS/"h7-results.json").read_bytes())["sha256"]
    tapes, signals = {}, {}
    for s in SYMBOLS:
        df = pd.read_csv(checked(ROOT/(s+"-5m.csv"), old[s]["csvSha256"]))
        if not np.array_equal(df.startMs, START+np.arange(N)*300000) or df.isna().any().any():
            raise ValueError("Invalid H11e tape")
        signals[s] = features(df)
        files = [Path("tmp/h7")/f"Bybit-{s[:3]}-{k}.json" for k in ("mark", "rates")]
        marks, rates = validate(*(json.loads(checked(p, h7[p.name]).read_bytes())["rows"] for p in files),
                                end=START+DAYS*DAY-SLOT)
        paid = np.zeros(N)
        for t, r in rates.items():
            if t > START:
                paid[(t-START)//300000] = r*marks[t-STEP][3]
        tapes[s] = (df.open.to_numpy(), df.close.to_numpy(), paid.cumsum())
    saved = pd.read_csv(checked(ROOT/"observations.csv", old["diagnostic"]["csvSha256"]))
    for group in ("event", "control"):
        expected = [(int((pd.Timestamp(t)-BASE).total_seconds()/3600), s)
                    for g, t, s in saved.itertuples(index=False) if g == group]
        if expected != schedule(signals, MAIN, group == "control"):
            raise ValueError("H11e schedule mismatch")
    return tapes, signals


def match(signals, events, controls):
    # Every admissible edge costs <=2. One lost match costs more than all real edges.
    n, m = len(events), len(controls)
    penalty = 2*n+1
    cost = np.full((n, m+n), float(penalty))
    cost[:, :m] = penalty*2
    for i, (t, s) in enumerate(events):
        for j, (u, a) in enumerate(controls):
            if s != a or (t < SPLIT) != (u < SPLIT):
                continue
            d = abs(signals[s].at[t, "drop"]-signals[s].at[u, "drop"])/.75
            v = abs(log2(signals[s].at[t, "volume"]/signals[s].at[u, "volume"]))
            if max(d, v) <= 1+1e-12:
                cost[i, j] = d+v
    ii, jj = linear_sum_assignment(cost)
    return [(int(i), int(j)) for i, j in zip(ii, jj) if j < m]


def shuffled(events, seed):
    rng = Random(seed)
    rows = []
    for t, s in events:
        lo, hi = (168, SPLIT) if t < SPLIT else (SPLIT, DAYS*24)
        while True:
            h = rng.randrange(lo, hi)
            if times(h, MAIN)[1] < N and all(abs(h-k) >= 24 for k, _ in rows):
                rows.append((h, s))
                break
    return sorted(rows)


def replay(tapes, rows, bps, rule=MAIN):
    capital = 1000.
    changes = np.zeros(DAYS)
    deals = []
    previous = -1
    for h, s in rows:
        start, end = times(h, rule)
        if not previous < start < end < N:
            raise ValueError("Overlapping position or unavailable exit")
        previous = end
        opens, closes, paid = tapes[s]
        p, q = opens[start], opens[end]
        units = capital*.5/p
        fees = units*(p+q)*bps/10000
        funding = -units*(paid[end]-paid[start])
        price = units*(q-p)
        net = price+funding-fees
        a, b = start//288, end//288
        if a != b:
            boundary = b*288
            mark = units*(closes[boundary-1]-p-p*bps/10000-paid[boundary]+paid[start])
            changes[a] += mark
            changes[b] -= mark
        changes[b] += net
        deals.append(dict(hour=h, symbol=s, price=price, funding=funding, costs=fees,
                          net=net, onNotional=net/(capital*.5)))
        capital += net
    equity = 1000+changes.cumsum()
    if not np.isclose(equity[-1], capital) or equity.min() <= 0:
        raise ValueError("Equity reconciliation failed")
    return equity, deals


def passive(tapes, bps):
    nav = np.full(DAYS, 1000.)
    for opens, closes, paid in tapes.values():
        units = 250/opens[0]
        accrual = paid[np.minimum(np.arange(1, DAYS+1)*288, N-1)]
        nav += units*(closes[287::288]-opens[0]-accrual)-250*bps/10000
        nav[-1] -= units*closes[-1]*bps/10000
    return nav


def daily(nav):
    return nav/np.r_[1000., nav[:-1]]-1


def metrics(nav):
    r = daily(nav)
    peak = np.maximum.accumulate(np.r_[1000., nav])[1:]
    return dict(total=nav[-1]/1000-1, mean=r.mean(), drawdown=(1-nav/peak).max(),
                sharpe=r.mean()/r.std(ddof=1)*sqrt(365) if r.std() else 0.)


def bootstrap(values, weeks, seed):
    _, ids = np.unique(weeks, return_inverse=True)
    sums, sizes = np.bincount(ids, weights=values), np.bincount(ids)
    sample = np.random.default_rng(seed).integers(len(sums), size=(10000, len(sums)))
    means = sums[sample].sum(axis=1)/sizes[sample].sum(axis=1)
    return [np.mean(values), *np.quantile(means, [.05, .95])]


def evaluate(tapes, schedules, controls, pairs, randoms, bps):
    variants = {}
    for name, rows in schedules.items():
        nav, deals = replay(tapes, rows, bps, GRID[name])
        variants[name] = dict(metrics(nav), trades=len(deals))
        if name == "main":
            base, trades = nav, deals
    events = schedules["main"]
    ctrl, other = replay(tapes, controls, bps)
    hold = passive(tapes, bps)
    sims = np.array([replay(tapes, rows, bps)[0] for rows in randoms])
    totals = sims[:, -1]/1000-1
    summaries = [metrics(n) for n in sims]
    median = {k: np.median([v[k] for v in summaries]) for k in summaries[0]}
    cash = np.full(DAYS, 1000.)
    references = dict(cash=cash, passive=hold, controls=ctrl)
    benchmarks = {k: metrics(v) for k, v in references.items()}
    benchmarks["randomMedian"] = median
    # 2023-01-01 is a Sunday. Monday starts a new UTC calendar week.
    weeks = (np.arange(DAYS)+6)//7
    comparisons = {k: daily(v) for k, v in references.items()}
    comparisons["randomMean"] = np.mean([daily(v) for v in sims], axis=0)
    intervals = {k: bootstrap(daily(base)-v, weeks, 1106) for k, v in comparisons.items()}
    pair_weeks = [(events[i][0]//24+6)//7 for i, _ in pairs]
    differences = [trades[i]["onNotional"]-other[j]["onNotional"] for i, j in pairs]
    paired = bootstrap(differences, pair_weeks, 1107) if pairs else None
    annual = Counter(2023+int(events[i][0] >= SPLIT) for i, _ in pairs)
    best = sorted(range(len(trades)), key=lambda i: -trades[i]["net"])[:ceil(.05*len(trades))]
    gain = sum(trades[i]["net"] for i in best)
    rest = [row for i, row in enumerate(events) if i not in best]
    tail = dict(count=len(best), net=gain, shareOfNet=gain/(base[-1]-1000) if base[-1] != 1000 else None,
                shareOfGains=gain/sum(max(0, d["net"]) for d in trades) if gain > 0 else None,
                without=metrics(replay(tapes, rest, bps)[0])["total"])
    main, passive_stats = variants["main"], benchmarks["passive"]
    delta = main["sharpe"]-passive_stats["sharpe"]
    p95 = np.quantile(totals, .95)
    gates = dict(positive=main["mean"] > 0, lower=intervals["cash"][1] > 0,
                 risk=delta >= 0 or (delta >= -.1 and main["drawdown"] <= passive_stats["drawdown"]*2/3),
                 random=main["total"] > p95, activity=len(events) >= 100,
                 neighbors=all(v["mean"] > 0 for k, v in variants.items() if k != "main"),
                 pairs=len(pairs) >= 60 and min(annual[2023], annual[2024]) >= 10,
                 effect=paired is not None and paired[1] > 0)
    return dict(variants=variants, benchmarks=benchmarks, intervals=intervals, paired=paired,
                random95=p95, randomBetter=int(sum(totals > main["total"])), tail=tail,
                totals={k: sum(d[k] for d in trades) for k in ("price", "funding", "costs", "net")},
                gates={k: bool(v) for k, v in gates.items()}, trades=trades, controls=other)


def prepare(signals):
    schedules = {k: [row for row in schedule(signals, rule) if times(row[0], rule)[1] < N]
                 for k, rule in GRID.items()}
    controls = [row for row in schedule(signals, MAIN, True) if times(row[0], MAIN)[1] < N]
    pairs = match(signals, schedules["main"], controls)
    return schedules, controls, pairs


if __name__ == "__main__":
    tapes, signals = load()
    schedules, controls, pairs = prepare(signals)
    events = schedules["main"]
    print(len(events), len(controls), len(pairs), Counter(2023+int(events[i][0] >= SPLIT) for i, _ in pairs))
    if sys.argv[1] != "design":
        randoms = [shuffled(events, seed) for seed in range(1, 201)]
        result = dict(pairs=pairs, normal=evaluate(tapes, schedules, controls, pairs, randoms, 11),
                      stress=evaluate(tapes, schedules, controls, pairs, randoms, 22))
        result["advance"] = all(result["stress"]["gates"].values())
        Path(sys.argv[1]).write_text(json.dumps(result, indent=2, allow_nan=False)+"\n", encoding="utf8")
        print(result["stress"]["gates"])
