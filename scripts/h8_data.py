"""Collect public Binance spot, USDT futures, mark candles and settlements."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runpy import run_path
from urllib.parse import urlencode
import json
import sys

DAY = 86400000
STEP = DAY // 6
START = 1625097600000  # 2021-07-01 UTC
FIRST = START - 120*DAY
END = START + 39*14*DAY
ASSETS = ("ADA", "BCH", "BNB", "DOT", "LTC", "XRP")
BASE = "https://fapi.binance.com/fapi/v1/"
ROUTES = dict(spot="https://api.binance.com/api/v3/klines", perp=BASE+"klines",
              mark=BASE+"markPriceKlines", rates=BASE+"fundingRate")


def fetch(folder, asset, name, first=FIRST, end=END):
    get = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]
    path = folder / f"{asset}-{name}.json"
    symbol = asset+"USDT"
    cursor = first
    rows, urls, shortened = {}, [], {}
    while cursor <= end+60000:
        params = dict(symbol=symbol, startTime=cursor, endTime=end+60000, limit=1000)
        if name != "rates":
            params["interval"] = "4h"
        url = ROUTES[name]+"?"+urlencode(params)
        page = json.loads(get(url))
        if not isinstance(page, list):
            raise ValueError(page)
        if not page:
            break
        urls.append(url)
        for row in page:
            if name == "rates":
                if row["symbol"] != symbol:
                    raise ValueError("unexpected instrument")
                t, value = int(row["fundingTime"]), float(row["fundingRate"])
            else:
                t, value = int(row[0]), list(map(float, row[1:5]))
                if int(row[6]) != t+STEP-1:
                    if name != "spot" or not t <= int(row[6]) < t+STEP or int(row[8]) <= 0:
                        raise ValueError("unexpected candle interval")
                    shortened[t] = int(row[6])
            if not cursor <= t <= end+60000:
                raise ValueError((asset, name, t, cursor))
            rows[t] = value
            cursor = t+1
        if len(page) < 1000:
            break
    path.write_text(json.dumps(dict(requests=urls, rows=rows, shortened=shortened), sort_keys=True), encoding="utf8")
    print(asset, name, len(rows), flush=True)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(fetch, root, a, k) for a in ASSETS for k in ROUTES]
        for job in jobs:
            job.result()
