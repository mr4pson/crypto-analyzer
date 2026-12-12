"""Frozen H8 transfer. No fitting or trading on the basis of diagnostic slices."""
from collections import defaultdict
from math import isclose
from pathlib import Path
from random import Random
from statistics import mean
import json
import sys

from h8 import SETTINGS, WINDOW, diagnostics, evaluate, fit, load, schedule
from h8_data import DAY, STEP
from h8_transfer_data import START, END, FIRST


def uniform(trades, seed):
    rng = Random(seed)
    groups = defaultdict(list)
    for row in trades:
        groups[row[0]].append(row)
    placed = []
    for start, rows in groups.items():
        free = (WINDOW-sum(t[2]-t[1] for t in rows))//STEP
        offsets = sorted(rng.sample(range(free+len(rows)), len(rows)))
        cursor = start
        for i, (_, s, e, y, x, b, _) in enumerate(rows):
            t = cursor+(offsets[i]-i)*STEP
            placed.append((start, t, t+e-s, y, x, b, rng.choice([-1, 1])))
            cursor += e-s
    return placed


def regime(data, t):
    change = mean(d["spot"][t-STEP][3]/d["spot"][t-STEP-30*DAY][3]-1 for d in data.values())
    return "up" if change >= .05 else "down" if change <= -.05 else "flat"


def flows(data, trades, bps, minutes=None, lag=0):
    """Full entry-to-exit cash flows, independently of incremental 4h equity."""
    capital, deals = 1000., []
    for window, entry, exit_time, y, x, b, side in trades:
        transfer = move = volume = 0.
        for a, w in ((y, side), (x, -side*b)):
            d = data[a]
            if lag:
                p, f = [minutes[f"{a}/{t}"]["opens"][lag] for t in (entry, exit_time)]
            else:
                p, f = [d["perp"][t][0] for t in (entry, exit_time)]
            qty = capital*.5*w/(1+b)/p
            move += qty*(f-p)
            volume += abs(qty)*(p+f)
            transfer -= qty*sum(d["mark"][t-STEP][3]*d["rates"][t]
                                for t in range(entry+STEP, exit_time+1, STEP) if t % (2*STEP) == 0)
        pnl = move+transfer-volume*bps/10000
        capital += pnl
        deals.append(dict(window=window, pair=y+"/"+x, pnl=pnl, move=move, funding=transfer, turnover=volume))
    return capital/1000-1, deals


def analyze(data, schedules, scale):
    results = evaluate(data, schedules, scale, START, END, uniform)
    trades = schedules[0]
    base = results["variants"][0]
    total, deals = flows(data, trades, scale*10)
    for key, actual in [("total", total), ("funding", sum(t["funding"] for t in deals)),
                        ("turnover", sum(t["turnover"] for t in deals))]:
        if not isclose(actual, base[key], abs_tol=1e-9, rel_tol=1e-10):
            raise ValueError("H8-R reconciliation failed: "+key)
    best = max(range(len(deals)), key=lambda i: deals[i]["pnl"], default=None)
    omit = flows(data, trades[:best]+trades[best+1:], scale*10)[0] if best is not None else 0.
    by_pair = {pair: flows(data, [t for t, d in zip(trades, deals, strict=True)
                                  if d["pair"] != pair], scale*10)[0]
               for pair in sorted({d["pair"] for d in deals})}
    results["checks"].update(omitBest=omit > 0, omitEachPair=bool(by_pair) and min(by_pair.values()) > 0)
    regimes = {}
    labels = {t: regime(data, t) for t in range(START, END, WINDOW)}
    for label in ("up", "flat", "down"):
        rows = [r for r in deals if labels[r["window"]] == label]
        regimes[label] = dict(windows=list(labels.values()).count(label), trades=len(rows),
                              active=len({r["window"] for r in rows}), pnl=sum(r["pnl"] for r in rows))
    results.update(deals=deals, bestIndex=best, omitBest=omit, omitPair=by_pair, regimes=regimes)
    return results


def run(root):
    data, hashes, shortened = load(root, FIRST, END)
    models = {l: {t: fit(data, t, l) for t in range(START, END, WINDOW)} for l in (60, 90, 120)}
    schedules = [schedule(data, models[l], z) for l, z in SETTINGS]
    result = dict(sha256=hashes, shortened=shortened, windows=diagnostics(models[90]),
                  trades=schedules[0], normal=analyze(data, schedules, 1), stress=analyze(data, schedules, 2),
                  extraCosts={str(b): flows(data, schedules[0], b)[0] for b in (30, 40)})
    result["go"] = all(result["stress"]["checks"].values())
    return result


if __name__ == "__main__":
    output = run(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(output, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(len(output["trades"]), output["stress"]["checks"])
