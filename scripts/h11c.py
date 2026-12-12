"""Reconstruct a separate candidate tape. Never modify the H11b cache."""
from concurrent.futures import ProcessPoolExecutor
import csv
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
from statistics import median
import sys

from h11a import WARM
from h11b import SYMBOLS, analyze, hourly, load_series, timestamp, trade_name
from h11c_fetch import DAYS, ETH, REBUILD

SLOTS = 288
FIELDS = ("open", "high", "low", "close", "volume")


def build(rows, start, symbol=ETH, *, boundaries=False):
    header = next(rows)
    ti, si, qi, pi, uid = [header.index(k) for k in ("timestamp", "symbol", "size", "price", "trdMatchID")]
    ids = set()
    bars = [None]*SLOTS
    direction = 0
    first = last = None
    gap = Decimal(0)
    for row in rows:
        if row[si] != symbol or not row[uid].strip() or row[uid] in ids:
            raise ValueError("Wrong contract or missing/duplicate trade ID")
        ids.add(row[uid])
        t, size, price = Decimal(row[ti])-start, Decimal(row[qi]), Decimal(row[pi])
        if not (t.is_finite() and 0 <= t < 86400 and size.is_finite() and size > 0
                and price.is_finite() and price > 0):
            raise ValueError("Invalid timestamp, price or size")
        if last is None:
            first = t
            first_id = row[uid]
        elif t != last:
            sign = 1 if t > last else -1
            if direction and direction != sign:
                raise ValueError("Mixed trade order")
            direction = sign
            gap = max(gap, abs(t-last))
        last = t
        last_id = row[uid]
        i = int(t)//300
        bar = bars[i]
        if bar is None:
            bars[i] = [price, price, price, price, size]
        else:
            bar[1] = max(bar[1], price)
            bar[2] = min(bar[2], price)
            bar[3] = price
            bar[4] += size
    if not ids:
        raise ValueError("Empty archive")
    if direction < 0:
        first, last = last, first
        first_id, last_id = last_id, first_id
        # Reverse the file order including ties. Only the endpoints change.
        for bar in bars:
            if bar:
                bar[0], bar[3] = bar[3], bar[0]
    stats = dict(
        trades=len(ids), reverse=direction < 0, empty=bars.count(None),
        maxGapSeconds=str(max(gap, first, 86400-last)))
    if boundaries:
        stats.update(first=str(start+first), last=str(start+last), firstId=first_id, lastId=last_id)
    return [tuple(b) if b else None for b in bars], stats


def daily(args, symbol=ETH):
    root, day = args
    file = root/trade_name(symbol, day)
    digest = sha256(file.read_bytes()).hexdigest()
    try:
        with gzip.open(file, "rt", encoding="utf-8-sig", newline="") as stream:
            bars, stats = build(csv.reader(stream), timestamp(day.year, day.month, day.day)//1000, symbol)
    except (ValueError, ArithmeticError, IndexError, OSError, EOFError, csv.Error, StopIteration) as exc:
        return [None]*SLOTS, dict(sha256=digest, error=str(exc) or type(exc).__name__, empty=SLOTS)
    return bars, dict(stats, sha256=digest)


def validate(candidate, original, split):
    if not 0 < split < len(candidate) <= len(original) or any(b is not None for b in original[:split]):
        raise ValueError("Unexpected replacement range")
    mismatches = {f: 0 for f in FIELDS}
    exact = 0
    for a, b in zip(candidate[split:], original[split:]):
        if a is not None and b is not None:
            exact += a == b
            for field, x, y in zip(FIELDS, a, b):
                mismatches[field] += x != y
    return dict(overlap=len(candidate)-split, exact=exact, mismatches=mismatches,
                accepted=None not in candidate and exact == len(candidate)-split)


def diagnostics(rebuilt, api):
    """Post-gate description only. Neither tape is corrected or spliced."""
    if not rebuilt or len(rebuilt) != len(api) or None in rebuilt or None in api:
        return None
    x, y = hourly(rebuilt), hourly(api)

    def sales(hours):
        return {i for i in range(WARM, len(hours))
                if hours[i][1]*100 <= hours[i][0]*99
                and hours[i][2] >= 2*median(row[2] for row in hours[i-WARM:i])}

    a, b = sales(x), sales(y)
    return dict(apiOpenEqualsPreviousClose=sum(p[3] == q[0] for p, q in zip(api, api[1:])),
                onlyOpenDiffers=sum(p[0] != q[0] and p[1:] == q[1:] for p, q in zip(rebuilt, api)),
                hourlyOpenDiffers=sum(p[0] != q[0] for p, q in zip(x, y)),
                maxOpenDifference=str(max(abs(p[0]-q[0]) for p, q in zip(rebuilt, api))),
                sumAbsVolumeDifference=str(sum(abs(p[4]-q[4]) for p, q in zip(rebuilt, api))),
                hoursAfterWarmup=max(0, len(x)-WARM), commonSales=len(a & b),
                tradesOnlySales=len(a-b), apiOnlySales=len(b-a))


def run(root, output):
    original = json.loads(Path("docs/research/h11b.json").read_bytes())
    tapes = {s: load_series(root, s) for s in SYMBOLS}
    for s, (_, _, digest) in tapes.items():
        if digest != original[s]["sha256"]:
            raise ValueError("Changed H11b input "+s)
    candidate, days = [], {}
    with ProcessPoolExecutor(4) as pool:
        for day, (bars, stats) in zip(DAYS, pool.map(daily, [(root, d) for d in DAYS])):
            candidate.extend(bars)
            days[str(day)] = stats
    if days["2021-01-15"]["sha256"] != original[ETH]["checks"]["2021-01-15"]["sha256"]:
        raise ValueError("Changed H11b January trade archive")
    split = REBUILD*SLOTS
    oi, bars, _ = tapes[ETH]
    report = validate(candidate, bars, split)
    report["diagnostics"] = diagnostics(candidate[split:], bars[split:len(candidate)])
    report["days"] = days
    with output.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(("startMs", *FIELDS))
        for i, bar in enumerate(candidate[:split]):
            if bar:
                writer.writerow((timestamp(2021)+i*300000, *bar))
    report["candidateSha256"] = sha256(output.read_bytes()).hexdigest()
    if report["accepted"]:
        reconstructed = candidate[:split]+bars[split:]
        digest = sha256((tapes[ETH][2]+report["candidateSha256"]).encode()).hexdigest()
        tapes[ETH] = (oi, reconstructed, digest)
        report["capacity"] = analyze(root, tapes)
    return report


if __name__ == "__main__":
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    Path(sys.argv[3]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print(result["accepted"], result["exact"], result["mismatches"])
