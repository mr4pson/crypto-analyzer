"""Offline capacity audit. No signals, returns or API candle substitutions."""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import sys

from h11b_depth import STEP, SYMBOLS, decode, normalize, route
from h11b_fetch import trade_name
from h11c import daily
from h11d_fetch import FIRST, END, QUARTERS, chunks

LENGTH = (END-FIRST).days


def catalog(raw, symbol):
    names = re.findall(r'href="('+re.escape(symbol)+r'\d{4}-\d{2}-\d{2}\.csv\.gz)"', raw.decode())
    dates = Counter(date.fromisoformat(name[len(symbol):-7]) for name in names)
    if not dates:
        raise ValueError("Unrecognized trade catalog for "+symbol)
    issues = [str(d) for i in range(LENGTH) if dates[d := FIRST+timedelta(days=i)] != 1]
    return {d for d in dates if dates[d] == 1}, dict(sha256=sha256(raw).hexdigest(),
                                                     earliest=str(min(dates)), missingOrDuplicate=issues)


def interest(root, symbol, *, values=False):
    digest = sha256()
    valid = []
    for start, n in chunks():
        path = route(symbol, "open-interest", start, n)
        raw = (root/(sha256(path.encode()).hexdigest()+".json")).read_bytes()
        digest.update(f"{path} {sha256(raw).hexdigest()}\n".encode())
        grid = normalize(decode(raw, symbol), "open-interest", start, n)
        for i in range(n):
            row = grid.get(start+i*STEP)
            valid.append(row[0] if row else None)
    if len(valid) != LENGTH*288:
        raise ValueError("Incorrect OI window")
    return (valid if values else [v is not None for v in valid]), digest.hexdigest()


def full_hours(valid):
    return [all(valid[i:i+13]) for i in range(0, len(valid)-12, 12)]


def summary(valid):
    hours = full_hours(valid)
    return dict(slots=len(valid), missing=valid.count(False), hours=len(hours),
                complete=sum(hours), passed=bool(hours) and sum(hours)*100 >= len(hours)*99)


def estimate(samples):
    sizes = [s["bytes"] for s in samples.values()]
    return dict(weightedBytes=sum(s["bytes"]*QUARTERS[d] for d, s in samples.items()),
                weightedTrades=sum(s["trades"]*QUARTERS[d] for d, s in samples.items())
                if all("trades" in s for s in samples.values()) else None,
                heavyBytes=max(sizes)*LENGTH, sampleBytes=sum(sizes))


def audit(root):
    common = None
    result = {}
    with ProcessPoolExecutor(3) as pool:
        jobs = {(s, d): pool.submit(daily, (root, d), s) for s in SYMBOLS for d in QUARTERS}
        for symbol in SYMBOLS:
            dates, files = catalog((root/(symbol+".html")).read_bytes(), symbol)
            common = dates if common is None else common & dates
            valid, digest = interest(root, symbol)
            oi = summary(valid)
            samples = {}
            for day in QUARTERS:
                bars, stats = jobs[symbol, day].result()
                start = (day-FIRST).days*288
                segment = valid[start:start+289]
                aligned = sum(segment[i] and bars[i-1] is not None for i in range(1, 288))
                hours = sum(ok and None not in bars[i*12:(i+1)*12]
                            for i, ok in enumerate(full_hours(segment)))
                samples[day] = dict(stats, bytes=(root/trade_name(symbol, day)).stat().st_size,
                                    aligned=aligned, jointHours=hours)
            passed = (not files["missingOrDuplicate"] and oi["passed"]
                      and all(s["empty"] == 0 and "error" not in s for s in samples.values()))
            result[symbol] = dict(catalog=files, oi=dict(oi, sha256=digest), cost=estimate(samples),
                                  samples={str(d): s for d, s in samples.items()}, passed=passed)
    early = sorted(d for d in common if d < date(2021, 1, 1))
    later = sum(END <= d < date(2026, 12, 1) for d in common)
    result["otherDates"] = dict(before2021=len(early), first=str(early[0]) if early else None,
                                later=later, laterExpected=(date(2026, 12, 1)-END).days)
    result["freeBytesAfterSamples"] = shutil.disk_usage(root).free
    result["passed"] = all(result[s]["passed"] for s in SYMBOLS)
    return result


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print("Full collection gate:", result["passed"])
