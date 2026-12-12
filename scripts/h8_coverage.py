"""Inspect the historical H8 clock and activity flags, without recording OHLC or rates."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import sys
from urllib.parse import urlencode

from h8_archives import FIRST, END, GET, ms
from h8_data import ASSETS, ROUTES, STEP

WARM = ms(FIRST-timedelta(days=120))
LAST = ms(END)


def grid(stamps, start, end, step, tolerance):
    seen = set()
    jitter = 0
    extra = []
    for t in stamps:
        slot = round(t/step)*step
        if abs(t-slot) > tolerance or slot in seen or not start <= slot <= end:
            extra.append(t)
            continue
        seen.add(slot)
        jitter = max(jitter, abs(t-slot))
    return dict(count=len(seen), jitterMs=jitter, extra=extra,
                missing=sorted(set(range(start, end+1, step))-seen))


def collect(root, asset, name):
    path = root/f"{asset}-{name}.json"
    if path.exists():
        return
    funding = name == "rates"
    tolerance = 60000 if funding else 0
    cursor = WARM-tolerance
    stamps, inactive, short, urls = [], [], [], []
    while cursor <= LAST+tolerance:
        params = dict(symbol=asset+"USDT", startTime=cursor, endTime=LAST+tolerance, limit=1000)
        if not funding:
            params["interval"] = "4h"
        url = ROUTES[name]+"?"+urlencode(params)
        page = json.loads(GET(url))
        if not isinstance(page, list):
            raise ValueError("Unexpected Binance API response")
        urls.append(url)
        for row in page:
            t = int(row["fundingTime"] if funding else row[0])
            if t < cursor or t > LAST+tolerance:
                raise ValueError(f"Unexpected timestamp {t}")
            if funding:
                if row["symbol"] != params["symbol"] or not row.get("fundingRate"):
                    raise ValueError("Incomplete funding observation")
            else:
                if int(row[6]) != t+STEP-1:
                    short.append(t)
                if name != "mark" and int(row[8]) <= 0:
                    inactive.append(t)
            stamps.append(t)
            cursor = t+1
        if not page:
            break
        if not funding and cursor > LAST:
            break
        if funding and stamps[-1] >= LAST:
            break
    record = grid(stamps, WARM, LAST, 2*STEP if funding else STEP, tolerance)
    record.update(shortened=short, inactive=inactive, requests=urls)
    path.write_text(json.dumps(record), encoding="utf8")
    print(asset, name, len(stamps), "missing", len(record["missing"]), "extra", len(record["extra"]), flush=True)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(collect, root, a, k) for a in ASSETS for k in ROUTES]
        for job in jobs:
            job.result()
