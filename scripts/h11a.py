"""Measure H11a input coverage and event capacity without forward returns."""
import csv
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
from statistics import median
import sys
from zipfile import ZipFile

from h11_data import DAYS, FIRST, KINDS, key, slots
from h11a_fetch import SYMBOLS

WARM = 168
BASE_TIME = datetime.combine(FIRST, datetime.min.time())


def read_day(root, symbol, kind, day, digest):
    name = Path(key(symbol, kind, day)).name
    raw = (root/name).read_bytes()
    checksum = sha256(raw).hexdigest()
    if checksum != (root/(name+".CHECKSUM")).read_text().split()[0]:
        raise ValueError("Checksum mismatch "+name)
    digest.update(f"{name} {checksum}\n".encode())
    with ZipFile(BytesIO(raw)) as archive:
        member, = archive.namelist()
        with archive.open(member) as stream:
            reader = csv.reader(TextIOWrapper(stream, encoding="utf-8-sig"))
            return slots(reader, symbol, kind, day, include_rows=True)[0]


def aggregate(rows):
    if any(r is None for r in rows):
        return None
    return Decimal(rows[0][1]), Decimal(rows[-1][4]), sum(Decimal(r[5]) for r in rows)


def timeline(root, symbol):
    digest = sha256()
    hours, oi = [], []
    for day in DAYS:
        metrics, bars = [read_day(root, symbol, k, day, digest) for k in KINDS]
        oi.extend(Decimal(metrics[t][2]) if t in metrics else None for t in range(288))
        for i in range(0, 288, 12):
            hours.append(aggregate([bars.get(t) for t in range(i, i+12)]))
    return hours, oi, digest.hexdigest()


def classify(hours, oi, i):
    previous = hours[i-WARM:i]
    if i < WARM or hours[i] is None or None in previous:
        return None
    opening, close, volume = hours[i]
    sale = close*100 <= opening*99 and volume >= 2*median(h[2] for h in previous)
    snapshots = oi[i*12:i*12+13]
    if len(snapshots) != 13 or None in snapshots:
        return sale, "missing"
    if sale:
        if snapshots[-1]*100 <= snapshots[0]*98:
            return sale, "event"
        if snapshots[-1] >= snapshots[0]:
            return sale, "control"
    return sale, "other"


def passes_coverage(usable, possible, sale, other):
    if not sale["hours"] or not other["hours"] or usable*100 < 99*possible:
        return False
    # Cross multiplication keeps both inclusive thresholds exact.
    excess = sale["missing"]*other["hours"]-other["missing"]*sale["hours"]
    return (sale["missing"]*100 <= 5*sale["hours"]
            and 100*excess <= 3*sale["hours"]*other["hours"])


def coverage(hours, oi, symbol):
    groups = {k: dict(hours=0, missing=0) for k in ("selloff", "ordinary")}
    events = {"event": [], "control": []}
    for i in range(WARM, len(hours)-1):
        result = classify(hours, oi, i)
        if result is None:
            continue
        sale, label = result
        group = groups["selloff" if sale else "ordinary"]
        group["hours"] += 1
        group["missing"] += label == "missing"
        if label in events:
            events[label].append((i, symbol))
    possible = len(hours)-1-WARM
    usable = sum(g["hours"] for g in groups.values())
    eligible = passes_coverage(usable, possible, groups["selloff"], groups["ordinary"])
    return dict(groups, possible=possible, usable=usable, invalidOI=oi.count(None),
                invalidHours=hours.count(None), eligible=eligible), events


def counts(records, base_time=BASE_TIME, final_year=DAYS[-1].year):
    years = {str(y): dict(raw=0, kept=0) for y in range(base_time.year, final_year+1)}
    last = -24
    by_symbol = dict.fromkeys(SYMBOLS, 0)
    for hour, symbol in sorted(records):
        year = years[str((base_time+timedelta(hours=hour)).year)]
        year["raw"] += 1
        if hour-last >= 24:
            last = hour
            year["kept"] += 1
            by_symbol[symbol] += 1
    kept = sum(by_symbol.values())
    return dict(raw=len(records), kept=kept, bySymbol=by_symbol, years=years,
                eligible=kept >= 100 and all(y["kept"] >= 10 for y in years.values()))


def audit(root):
    report = {}
    combined = {"event": [], "control": []}
    for symbol in SYMBOLS:
        hours, oi, digest = timeline(root, symbol)
        stats, events = coverage(hours, oi, symbol)
        report[symbol] = dict(stats, sha256=digest)
        for label, records in events.items():
            report[symbol][label] = counts(records)
            combined[label].extend(records)
    report["combined"] = {label: counts(rows) for label, rows in combined.items()}
    report["eligible"] = (all(report[s]["eligible"] for s in SYMBOLS)
                          and all(group["eligible"] for group in report["combined"].values()))
    return report


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print("H11a data gate:", result["eligible"])
