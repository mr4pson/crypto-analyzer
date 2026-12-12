"""Binance spot hourly klines for the frozen H8 universe, including quote taker volume."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
from runpy import run_path
import sys
from urllib.parse import urlencode

from h8_data import ASSETS, ROUTES

HOUR = 3600000
START = int(datetime(2023, 5, 1, tzinfo=timezone.utc).timestamp()*1000)
END = int(datetime(2026, 1, 1, tzinfo=timezone.utc).timestamp()*1000)
FIRST = START-168*HOUR


def collect(root, asset):
    get = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]
    requests, rows = [], []
    for t in range(FIRST, END+1, 1000*HOUR):
        url = ROUTES["spot"]+"?"+urlencode(dict(symbol=asset+"USDT", interval="1h",
            startTime=t, endTime=min(END, t+999*HOUR), limit=1000))
        page = json.loads(get(url))
        if not isinstance(page, list):
            raise ValueError(page)
        requests.append(url)
        rows.extend(page)
    (root/(asset+".json")).write_text(json.dumps(dict(requests=requests, rows=rows)), encoding="utf8")
    print(asset, len(rows), flush=True)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    folder.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda asset: collect(folder, asset), ASSETS))
