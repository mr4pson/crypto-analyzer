"""H11e: continuous selloff counts from verified daily files. No forward returns."""
from collections import Counter
from datetime import datetime, time, timedelta
from decimal import Decimal
from hashlib import sha256
import csv
import json
from pathlib import Path
import sys

from h11a import counts, coverage
from h11b import hourly, timestamp
from h11c import FIELDS
from h11d import interest
from h11e_build import REFERENCE, read
from h11e_fetch import ROOT, SAMPLE, DAYS, SYMBOLS, trade_name


def boundary(previous, current):
    gap = Decimal(current["first"])-Decimal(previous["last"])
    if gap <= 0 or previous["lastId"] == current["firstId"]:
        raise ValueError("Non-increasing time or repeated ID across midnight")
    return gap


def checked_day(data, day, symbol, expected):
    if data["symbol"] != symbol or data["day"] != str(day) or data["sha256"] != expected:
        raise ValueError(f"Wrong archive {symbol} {day}")
    start = timestamp(day.year, day.month, day.day)//1000
    stats = data["stats"]
    if not start <= Decimal(stats["first"]) <= Decimal(stats["last"]) < start+86400:
        raise ValueError("Trades outside UTC day")
    rows = data["bars"]
    if len(rows) != 288 or rows.count(None) != stats["empty"] or stats["trades"] < 288-stats["empty"]:
        raise ValueError("Invalid daily grid")
    bars = []
    for row in rows:
        if row is None:
            bars.append(None)
            continue
        bar = tuple(map(Decimal, row))
        o, h, low, c, _ = bar
        if not all(x.is_finite() and x > 0 for x in bar) or not low <= min(o, c) <= max(o, c) <= h:
            raise ValueError("Invalid OHLCV")
        bars.append(bar)
    return bars


def tape(symbol):
    oi, digest = interest(SAMPLE, symbol, values=True)
    reference = REFERENCE[symbol]
    if digest != reference["oi"]["sha256"]:
        raise ValueError("Changed OI responses")
    bars, gaps, manifest = [], {}, sha256()
    trades = size = 0
    previous = None
    for day in DAYS:
        name = trade_name(symbol, day)
        path = ROOT/"days"/(name+".json")
        sample = reference["samples"].get(str(day))
        expected = sample["sha256"] if sample else (ROOT/"raw"/name).with_suffix(".sha256").read_text()
        data = read(path)
        bars.extend(checked_day(data, day, symbol, expected))
        stats = data["stats"]
        if previous:
            gaps[str(day)] = boundary(previous, stats)
        previous = stats
        trades += stats["trades"]
        size += data["size"]
        manifest.update(f"{name} {expected} {sha256(path.read_bytes()).hexdigest()}\n".encode())
    if len(oi) != len(bars):
        raise ValueError("Unequal time axes")
    info = dict(days=len(DAYS), trades=trades, bytes=size, emptyBars=bars.count(None),
                midnights=len(gaps), maxMidnightGapSeconds=str(max(gaps.values())),
                longMidnightGaps={d: str(g) for d, g in gaps.items() if g >= 300},
                oiSha256=digest, manifestSha256=manifest.hexdigest())
    return bars, oi, info


def export(symbol, bars, oi):
    path = ROOT/(symbol+"-5m.csv")
    temp = path.with_suffix(".part")
    with temp.open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["startMs", *FIELDS, "oiAtStart"])
        start = timestamp(2023)
        for i, (bar, value) in enumerate(zip(bars, oi, strict=True)):
            writer.writerow([start+i*300000, *(bar or [None]*5), value])
    temp.replace(path)
    return sha256(path.read_bytes()).hexdigest()


def summarize(records):
    return counts(records, datetime.combine(DAYS[0], time()), DAYS[-1].year)


def matching_capacity(groups, output):
    """Descriptive upper bound only. No actual matching or outcome data."""
    counts_by_cell = Counter()
    with output.open("w", newline="", encoding="utf8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["group", "hourStartUTC", "symbol"])
        for label, records in groups.items():
            last = -24
            for index, symbol in sorted(records):
                if index-last < 24:
                    continue
                last = index
                stamp = datetime.combine(DAYS[0], time())+timedelta(hours=index)
                counts_by_cell[stamp.year, symbol, label] += 1
                writer.writerow([label, stamp.isoformat()+"Z", symbol])
    cells = {f"{year}-{symbol}": {k: counts_by_cell[year, symbol, k] for k in groups}
             for year in range(DAYS[0].year, DAYS[-1].year+1) for symbol in SYMBOLS}
    return dict(cells=cells, maxPairs=sum(min(cell.values()) for cell in cells.values()),
                csvSha256=sha256(output.read_bytes()).hexdigest())


def audit():
    report = {}
    combined = {"event": [], "control": []}
    for symbol in SYMBOLS:
        bars, oi, info = tape(symbol)
        stats, groups = coverage(hourly(bars), oi, symbol)
        report[symbol] = dict(stats, **info, csvSha256=export(symbol, bars, oi))
        for label, rows in groups.items():
            combined[label].extend(rows)
            report[symbol][label] = summarize(rows)
    report["combined"] = {label: summarize(rows) for label, rows in combined.items()}
    report["eligible"] = all(report[s]["eligible"] for s in SYMBOLS) and all(
        g["eligible"] for g in report["combined"].values())
    report["diagnostic"] = matching_capacity(combined, ROOT/"observations.csv")
    return report


if __name__ == "__main__":
    result = audit()
    Path(sys.argv[1]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print("H11e data gate", result["eligible"])
