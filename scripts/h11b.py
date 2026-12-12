"""Offline replication of H11a coverage on an earlier Bybit period."""
import csv
from datetime import datetime, timezone
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from h11a import counts, coverage
from h11b_depth import KINDS, STEP, SYMBOLS, decode, normalize, route, timestamp
from h11b_fetch import DATES, END, START, pages, trade_name

BASE = datetime(2021, 1, 1)


def series(root, symbol, kind, digest):
    result = []
    for _, _, start, n in pages(symbol, kind):
        path = route(symbol, kind, start, n)
        raw = (root/(sha256(path.encode()).hexdigest()+".json")).read_bytes()
        digest.update(f"{path} {sha256(raw).hexdigest()}\n".encode())
        values = normalize(decode(raw, symbol), kind, start, n)
        result.extend(values.get(start+i*STEP) for i in range(n))
    if len(result)*STEP != END-START:
        raise ValueError("Wrong timeline length")
    return result


def hourly(bars):
    result = []
    for i in range(0, len(bars), 12):
        block = bars[i:i+12]
        if len(block) != 12 or None in block:
            result.append(None)
        else:
            result.append((block[0][0], block[-1][3], sum(b[4] for b in block)))
    return result


def compare_trades(file, symbol, day, bars):
    begin = timestamp(*map(int, day.split("-")))
    offset = (begin-START)//STEP
    available = {i for i in range(288) if bars[offset+i] is not None}
    if not file.exists():
        return dict(verified=False, missingFile=True)
    volumes = {}
    with gzip.open(file, "rt", encoding="utf-8-sig") as stream:
        for row in csv.DictReader(stream):
            if row["symbol"] != symbol:
                raise ValueError("Trade symbol mismatch")
            slot = (int(float(row["timestamp"]))*1000-begin)//STEP
            if not 0 <= slot < 288:
                raise ValueError("Trade outside UTC date")
            size = Decimal(row["size"])
            if not size.is_finite() or size <= 0:
                raise ValueError("Invalid trade size")
            volumes[slot] = volumes.get(slot, Decimal(0))+size
    trades = set(volumes)
    matches = sum(volumes[i] == bars[offset+i][4] for i in trades & available)
    return dict(verified=matches == 288, volumeMatches=matches, trades=len(trades),
                bars=len(available), tradesOnly=len(trades-available), barsOnly=len(available-trades),
                sha256=sha256(file.read_bytes()).hexdigest())


def summarize(rows):
    return counts(rows, BASE, 2022)


def load_series(root, symbol):
    digest = sha256()
    oi = [v[0] if v else None for v in series(root, symbol, KINDS[0], digest)]
    bars = series(root, symbol, KINDS[1], digest)
    return oi, bars, digest.hexdigest()


def analyze(root, tapes=None):
    combined = {"event": [], "control": []}
    report = {}
    for symbol in SYMBOLS:
        oi, bars, digest = load_series(root, symbol) if tapes is None else tapes[symbol]
        checks = {d: compare_trades(root/trade_name(symbol, d), symbol, d, bars) for d in DATES}
        stats, events = coverage(hourly(bars), oi, symbol)
        first = next((i for i, row in enumerate(bars) if row), None)
        first_bar = datetime.fromtimestamp((START+first*STEP)/1000, timezone.utc).isoformat() if first is not None else None
        report[symbol] = dict(stats, sha256=digest, checks=checks,
                              firstBar=first_bar, invalidBars=bars.count(None))
        for label, rows in events.items():
            report[symbol][label] = summarize(rows)
            combined[label].extend(rows)
    report["combined"] = {label: summarize(rows) for label, rows in combined.items()}
    report["eligible"] = (all(report[s]["eligible"] and all(c["verified"] for c in report[s]["checks"].values())
                              for s in SYMBOLS) and all(g["eligible"] for g in report["combined"].values()))
    return report


if __name__ == "__main__":
    result = analyze(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print("Bybit coverage passed:", result["eligible"])
