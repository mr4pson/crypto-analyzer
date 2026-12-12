"""Fetch public USDT perpetual funding and 4-hour mark candles. No account data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from runpy import run_path
from urllib.parse import urlencode
import json
import sys

get = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]
START = 1672531200000
END = 1790812800000  # 2026-10-01 UTC, include the 00:00-04:00 candle


def collect(venue, asset, funding):
    symbol = asset + "USDT"
    bybit = venue == "Bybit"
    name = "rates" if funding else "mark"
    params = {"symbol": symbol, "limit": 1000}
    if bybit:
        url = "https://api.bybit.com/v5/market/" + ("funding/history" if funding else "mark-price-kline")
        params.update(category="linear", limit=200 if funding else 1000)
    else:
        url = "https://fapi.binance.com/fapi/v1/" + ("fundingRate" if funding else "markPriceKlines")
    if not funding:
        params["interval"] = "240" if bybit else "4h"
    rows, requests = {}, []
    forward = funding and not bybit
    cursor = START if forward else END + 60000
    while True:
        if forward:
            params.update(startTime=cursor, endTime=END + 60000)
        else:
            params["endTime" if funding or not bybit else "end"] = cursor
        request = url + "?" + urlencode(params)
        batch = json.loads(get(request))
        if bybit:
            if batch["retCode"] != 0:
                raise ValueError(batch["retMsg"])
            batch = batch["result"]["list"]
        if not isinstance(batch, list):
            raise ValueError(batch)
        if not batch:
            break
        stamps = []
        for row in batch:
            if funding:
                if row["symbol"] != symbol:
                    raise ValueError("unexpected market")
                t = int(row["fundingRateTimestamp" if bybit else "fundingTime"])
                v = float(row["fundingRate"])
            else:
                t, v = int(row[0]), list(map(float, row[1:5]))
            stamps.append(t)
            if START <= t <= END + 60000:
                if t in rows:
                    raise ValueError((venue, asset, name, t))
                rows[t] = v
        requests.append(request)
        nxt = max(stamps)+1 if forward else min(stamps)-1
        if (nxt <= cursor if forward else nxt >= cursor):
            raise ValueError("pagination stalled")
        cursor = nxt
        if cursor < START or cursor > END+60000:
            break
    print(venue, asset, name, len(rows), flush=True)
    return dict(requests=requests, rows=rows)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = {(venue, asset, name): pool.submit(collect, venue, asset, name == "rates")
                for venue in ("Bybit", "Binance") for asset in ("BTC", "ETH")
                for name in ("mark", "rates")}
        for key, future in jobs.items():
            (root / ("-".join(key)+".json")).write_text(json.dumps(future.result(), sort_keys=True), encoding="utf8")
