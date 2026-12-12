"""Bybit public data capacity only. Cache every successful response by URL."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
import sys
from threading import local
from time import sleep
from urllib.parse import urlencode

from h11a_fetch import SYMBOLS
from h11_data import STEP

state = local()
KINDS = ("open-interest", "kline")


def timestamp(year, month=1, day=1):
    return int(datetime(year, month, day, tzinfo=timezone.utc).timestamp())*1000


def route(symbol, kind, start, n):
    end = start+n*STEP-1
    args = dict(category="linear", symbol=symbol, limit=n)
    if kind == "open-interest":
        args.update(intervalTime="5min", startTime=start, endTime=end)
    else:
        args.update(interval=5, start=start, end=end)
    return "/v5/market/"+kind+"?"+urlencode(args)


def decode(raw, symbol):
    payload = json.loads(raw)
    if payload["retCode"] != 0:
        raise ValueError((payload["retCode"], payload["retMsg"]))
    result = payload["result"]
    if result["symbol"] != symbol or result["category"] != "linear":
        raise ValueError("Unexpected contract")
    return result["list"]


def fetch(path, symbol):
    for attempt in range(5):
        if not getattr(state, "conn", None):
            state.conn = HTTPSConnection("api.bybit.com", timeout=30)
        try:
            state.conn.request("GET", path)
            response = state.conn.getresponse()
            raw = response.read()
            if response.status in (401, 403, 451):
                raise RuntimeError(f"Access denied HTTP {response.status}")
            if response.status != 200:
                raise OSError(f"HTTP {response.status}")
            decode(raw, symbol)
            return raw
        except (OSError, HTTPException, ValueError):
            state.conn.close()
            state.conn = None
            if attempt == 4:
                raise
            sleep(2**attempt)


def normalize(rows, kind, start, n):
    valid = {}
    seen = Counter()
    for row in rows:
        oi = kind == "open-interest"
        stamp = int(row["timestamp"] if oi else row[0])
        if not start <= stamp < start+n*STEP or stamp % STEP:
            raise ValueError(f"Outside requested grid: {stamp} at {start}")
        seen[stamp] += 1
        values = tuple(map(Decimal, [row["openInterest"]] if oi else row[1:6]))
        if not all(x.is_finite() and x > 0 for x in values):
            continue
        if not oi:
            o, h, low, c, _ = values
            if not low <= min(o, c) <= max(o, c) <= h:
                continue
        valid[stamp] = values
    return {t: v for t, v in valid.items() if seen[t] == 1}


def page(root, symbol, kind, start, n):
    path = route(symbol, kind, start, n)
    file = root/(sha256(path.encode()).hexdigest()+".json")
    raw = file.read_bytes() if file.exists() else fetch(path, symbol)
    rows = decode(raw, symbol)
    values = normalize(rows, kind, start, n)
    if not file.exists():
        file.write_bytes(raw)
    return values, sha256(raw).hexdigest()


def sample(root, symbol, year, month):
    t = timestamp(year, month, 15)
    (oi, a), (bars, b) = [page(root, symbol, k, t, 12) for k in KINDS]
    return dict(oi=len(oi), bars=len(bars), joint=len(oi.keys() & bars.keys()), hashes=[a, b])


def gaps(samples):
    return [f"{y}Q{q+1}" for y in (2021, 2022) for q in range(4)
            if not any(samples[f"{y}-{m:02}"]["joint"] == 12 for m in range(3*q+1, 3*q+4))]


def audit(root):
    root.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(5) as pool:
        def collect(first, last):
            jobs = {(s, f"{y}-{m:02}"): pool.submit(sample, root, s, y, m)
                    for s in SYMBOLS for y in range(first, last+1) for m in range(1, 13)
                    if (y, m) < (2026, 12)}
            return {s: {d: job.result() for (a, d), job in jobs.items() if a == s} for s in SYMBOLS}

        primary = collect(2021, 2022)
        missing = {s: gaps(data) for s, data in primary.items()}
        report = dict(primary=primary, failedQuarters=missing)
        if any(missing.values()):
            report["diagnostic"] = collect(2023, 2026)
        return report


if __name__ == "__main__":
    result = audit(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2)+"\n", encoding="utf8")
    print(result["failedQuarters"])
