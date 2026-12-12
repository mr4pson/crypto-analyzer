"""Post-audit diagnostic only. Never overwrite or fill original candles."""
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date
from hashlib import sha256
from io import TextIOWrapper
import json
from pathlib import Path
import sys
from zipfile import ZipFile

from h11_data import STEP, key
from h11a_fetch import SYMBOLS, cache

DATES = ("2023-09-12", "2024-10-28", "2025-01-29", "2025-08-29")


def rows(path):
    with ZipFile(path) as archive:
        member, = archive.namelist()
        with archive.open(member) as stream:
            for row in csv.reader(TextIOWrapper(stream, encoding="utf-8-sig")):
                if row[0] not in ("open_time", "agg_trade_id"):
                    yield row


def check(trades, stamps):
    pending = sorted(stamps, reverse=True)
    result = {}
    previous = None
    for row in trades:
        t = int(row[5])
        if previous and t < previous[0]:
            raise ValueError("Out-of-order aggregate trade")
        while pending and t >= pending[-1]:
            start = pending.pop()
            if not previous:
                raise ValueError("Missing previous trade")
            result[str(start)] = dict(inside=t < start+STEP, previousTime=previous[0], nextTime=t,
                                      idGap=int(row[3])-previous[1]-1, aggregateGap=int(row[0])-previous[2]-1)
        if not pending:
            break
        previous = (t, int(row[4]), int(row[0]))
    if pending:
        raise ValueError("Missing next trade")
    return result


def audit(root, symbol, day):
    bars = root/Path(key(symbol, "klines", date.fromisoformat(day))).name
    stamps = [int(r[0]) for r in rows(bars) if float(r[5]) == 0]
    name = f"data/futures/um/daily/aggTrades/{symbol}/{symbol}-aggTrades-{day}.zip"
    cache(root, name)
    file = root/Path(name).name
    return dict(sha256=sha256(file.read_bytes()).hexdigest(), gaps=check(rows(file), stamps))


if __name__ == "__main__":
    with ThreadPoolExecutor(2) as pool:
        jobs = {s+"-"+d: pool.submit(audit, Path(sys.argv[1]), s, d) for s in SYMBOLS for d in DATES}
        results = {k: job.result() for k, job in jobs.items()}
    Path(sys.argv[2]).write_text(json.dumps(results, indent=2)+"\n")
