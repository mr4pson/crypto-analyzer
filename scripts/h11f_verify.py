"""Independent audit of H11f using Decimal, raw UTC timestamps and H11e observations."""
import csv
from datetime import datetime
from decimal import Decimal as D
import json
from pathlib import Path
from statistics import median
import sys

HOUR = 3600000
ORIGIN = 1672531200000


def source(symbol):
    with Path(f"tmp/h11e/{symbol}-5m.csv").open() as stream:
        candles = {int(r["startMs"]): (D(r["open"]), D(r["close"]), D(r["volume"]))
                   for r in csv.DictReader(stream)}

    def read(kind):
        raw = Path(f"tmp/h7/Bybit-{symbol[:3]}-{kind}.json").read_bytes()
        return json.loads(raw, parse_float=D)["rows"]

    mark = read("mark")
    payments = {int(t): D(rate)*D(mark[str(int(t)-4*HOUR)][3]) for t, rate in read("rates").items()
                if ORIGIN < int(t) < 1735689600000}
    return candles, payments


def observation(data, row):
    t = int(datetime.fromisoformat(row["hourStartUTC"]).timestamp()*1000)
    symbol = row["symbol"]
    candles, payments = data[symbol]
    step = HOUR//12

    def volume(start):
        return sum(candles[start+j*step][2] for j in range(12))

    drop = 1-candles[t+11*step][1]/candles[t][0]
    multiple = volume(t)/median(volume(t-i*HOUR) for i in range(1, 169))
    start = t+HOUR+2*step
    end = start+4*HOUR
    entry, exit_price = candles[start][0], candles[end][0]
    transfer = sum(amount for stamp, amount in payments.items() if start < stamp <= end)
    return (symbol, row["hourStartUTC"][:4], drop, multiple, entry, exit_price, transfer, (t-ORIGIN)//HOUR)


def edges(events, controls):
    return [[j for j, b in enumerate(controls) if a[:2] == b[:2] and abs(a[2]-b[2]) <= D(".0075")
             and b[3]/2 <= a[3] <= 2*b[3]] for a in events]


def cardinality(graph):
    owner = {}

    def assign(i, seen):
        for j in graph[i]:
            if j not in seen:
                seen.add(j)
                if j not in owner or assign(owner[j], seen):
                    owner[j] = i
                    return True
        return False

    return sum(assign(i, set()) for i in range(len(graph)))


def reconcile(rows, trades, cost):
    capital = D(1000)
    factors = []
    for row, trade in zip(rows, trades, strict=True):
        symbol, _, _, _, p, q, transfer, hour = row
        assert (symbol, hour) == (trade["symbol"], trade["hour"])
        change = (q-p-transfer-cost*(p+q))/(2*p)
        assert abs(capital*change-D(str(trade["net"]))) < D("1e-9")
        capital *= 1+change
        factors.append(change)
    return factors, capital/1000-1


def verify(report):
    data = {s: source(s) for s in ("BTCUSDT", "ETHUSDT")}
    with Path("tmp/h11e/observations.csv").open() as stream:
        observations = list(csv.DictReader(stream))
    events, controls = [[observation(data, r) for r in observations if r["group"] == g]
                        for g in ("event", "control")]
    graph = edges(events, controls)
    pairs = report["pairs"]
    assert cardinality(graph) == len(pairs) == len(set(i for i, _ in pairs)) == len(set(j for _, j in pairs))
    assert all(j in graph[i] for i, j in pairs)
    for mode, bps in [("normal", 11), ("stress", 22)]:
        result = report[mode]
        returns, total = reconcile(events, result["trades"], D(bps)/10000)
        other, benchmark = reconcile(controls, result["controls"], D(bps)/10000)
        gap = sum(2*(returns[i]-other[j]) for i, j in pairs)/len(pairs)
        best = sorted(range(len(events)), key=lambda i: -result["trades"][i]["net"])[:(len(events)+19)//20]
        rest = D(1)
        for i, change in enumerate(returns):
            if i not in best:
                rest *= 1+change
        for actual, expected in [(total, result["variants"]["main"]["total"]),
                                 (benchmark, result["benchmarks"]["controls"]["total"]),
                                 (gap, result["paired"][0]), (rest-1, result["tail"]["without"])]:
            assert abs(actual-D(str(expected))) < D("1e-12")
        print(mode, len(pairs), "pairs verified, return", float(total), "without top trades", float(rest-1))


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    verify(json.loads(Path(sys.argv[1]).read_bytes()))
