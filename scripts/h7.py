"""Quarterly H7 feasibility screen. Monetary results are fractions of total capital."""
from datetime import datetime, timezone
from hashlib import sha256
from itertools import combinations, pairwise
import json
from math import isfinite
from pathlib import Path
from random import Random
from runpy import run_path
from statistics import mean
import sys

DAY = 86400000
STEP = DAY // 6
SLOT = 2*STEP
START = 1672531200000
END = 1790812800000
VENUES = ("Binance", "Bybit", "OKX")
DATES = [int(datetime(y, m, 1, 4, tzinfo=timezone.utc).timestamp()*1000)
         for y in range(2023, 2027) for m in (1, 4, 7, 10)][1:]


def validate(mark, rates, start=START, end=END):
    candles = {int(t): bar for t, bar in mark.items() if start <= int(t) <= end}
    if sorted(candles) != list(range(start, end+1, STEP)):
        raise ValueError("missing or misaligned mark candles")
    for o, h, low, close in candles.values():
        if not 0 < low <= min(o, close) <= max(o, close) <= h < float("inf"):
            raise ValueError("invalid mark OHLC")
    grid = {}
    for t, rate in rates.items():
        t = int(t)
        if not start-60000 <= t <= end+60000:
            continue
        slot = round(t/SLOT)*SLOT
        if abs(slot-t) > 60000 or slot in grid or not isfinite(rate):
            raise ValueError("invalid funding slot")
        grid[slot] = rate
    if sorted(grid) != list(range(start, end+1, SLOT)):
        raise ValueError("missing funding")
    return candles, grid


def load(folder, okx):
    hashes = {}

    def read(path):
        raw = path.read_bytes()
        hashes[path.name] = sha256(raw).hexdigest()
        return json.loads(raw)

    history = read(okx)["markets"]
    merge = run_path(str(Path(__file__).with_name("h4-okx.py")))["funding_data"]
    data = {}
    for asset in ("BTC", "ETH"):
        item = history[asset+"-USDT"]
        merged, audit = merge(item["archiveRates"], item["recent"], END+60001)
        if audit["differentFromRealized"]:
            raise ValueError("OKX realized and archive rates disagree")
        data[asset] = {"OKX": validate(item["mark"], merged)}
        for venue in VENUES[:2]:
            data[asset][venue] = validate(*(read(folder/f"{venue}-{asset}-{name}.json")["rows"]
                                            for name in ("mark", "rates")))
    return data, hashes


def totals(data, start, end):
    return {venue: sum(rates[t] for t in range((start//SLOT+1)*SLOT, end, SLOT))
            for venue, (_, rates) in data.items()}


def select(data, entry, venues):
    scores = totals(data, entry-90*DAY, entry)
    ranked = sorted(venues, key=lambda v: (scores[v], v))
    return ranked[0], ranked[-1]


def leg(series, start, end, side, qty, cost):
    bars, rates = series
    entry = bars[start-STEP][3]
    fee = qty*entry*cost
    carry = 0
    reserve = .5-fee-.01*qty*entry
    for u in range(start, end, STEP):
        _, high, low, close = bars[u]
        extreme = low if side == 1 else high
        reserve = min(reserve, .5-fee+carry+qty*(side*(extreme-entry)-.01*extreme))
        t = u+STEP
        if t % SLOT == 0:
            carry -= side*qty*close*rates[t]
        move = side*qty*(close-entry)
        reserve = min(reserve, .5-fee+carry+move-.01*qty*close)
    fee += qty*close*cost
    return move, carry, fee, min(reserve, .5-fee+carry+move)


def quarter(data, start, end, venues, cost):
    long, short = select(data, start, venues)
    qty = .25/max(data[v][0][start-STEP][3] for v in (long, short))
    legs = [leg(data[v], start, end, side, qty, cost) for v, side in ((long, 1), (short, -1))]
    spread, funding, execution = [sum(x) for x in list(zip(*legs))[:3]]
    hurdle = .03*(end-start)/DAY/365
    return dict(date=datetime.fromtimestamp(start/1000, timezone.utc).date().isoformat(),
                long=long, short=short, spread=spread, funding=funding, execution=execution,
                capital=hurdle, net=spread+funding-execution-hurdle, reserve=min(x[3] for x in legs))


def summarize(rows):
    results = [r["net"] for r in rows]
    rng = Random(20261212)
    boot = sorted(sum(rng.choices(results, k=len(rows)))/len(rows) for _ in range(10000))
    avg = {k: mean(row[k] for row in rows) for k in ("net", "spread", "funding", "execution", "capital")}
    wins = sum(x > 0 for x in results)
    reserve = min(row["reserve"] for row in rows)
    return dict(**avg, interval=[boot[499], boot[9499]], wins=wins, reserve=reserve,
                simulate=avg["net"] > 0 and boot[499] > 0 and wins >= 8 and reserve > 0)


def evaluate(data):
    report = {}
    for name, cost in (("normal", .001), ("stress", .002)):
        for venues in (VENUES, *combinations(VENUES, 2)):
            rows = [quarter(data, start, end, venues, cost) for start, end in pairwise(DATES)]
            key = "primary" if venues == VENUES else "/".join(venues)
            report.setdefault(name, {})[key] = summarize(rows)
            if venues == VENUES:
                report[name][key]["quarters"] = rows
    # Hindsight diagnostic only. Prices and trading decisions never use this series.
    report["futureRateRanges"] = []
    for start, end in pairwise(DATES):
        rates = totals(data, start, end).values()
        report["futureRateRanges"].append(max(rates)-min(rates))
    return report


if __name__ == "__main__":
    inputs, digests = load(Path(sys.argv[1]), Path(sys.argv[2]))
    output = {"sha256": digests, "markets": {a: evaluate(d) for a, d in inputs.items()}}
    Path(sys.argv[3]).write_text(json.dumps(output, allow_nan=False, indent=2)+"\n", encoding="utf8")
    for asset, result in output["markets"].items():
        print(asset, "simulate:", result["stress"]["primary"]["simulate"])
