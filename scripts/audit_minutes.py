"""Collect one-minute execution proxies for the 19 frozen H8 trades only."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from runpy import run_path
import sys
from urllib.parse import urlencode

from h8_data import ROUTES

get = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]


def collect(key):
    asset, stamp = key
    url = ROUTES["perp"]+"?"+urlencode(dict(symbol=asset+"USDT", interval="1m", startTime=stamp, limit=6))
    raw = get(url)
    rows = json.loads(raw)
    if [r[0] for r in rows] != [stamp+i*60000 for i in range(6)] or any(int(r[8]) <= 0 for r in rows):
        raise ValueError(key)
    return f"{asset}/{stamp}", dict(url=url, sha256=hashlib.sha256(raw).hexdigest(),
                                   opens=[float(r[1]) for r in rows])


if __name__ == "__main__":
    trades = json.loads(Path("docs/research/h8-results.json").read_text())["trades"]
    keys = sorted({(a, t) for _, s, e, y, x, *_ in trades for a in (y, x) for t in (s, e)})
    with ThreadPoolExecutor(4) as pool:
        prices = dict(pool.map(collect, keys))
    Path(sys.argv[1]).write_text(json.dumps(prices, indent=2)+"\n")
    print(len(prices), "validated minute windows")
