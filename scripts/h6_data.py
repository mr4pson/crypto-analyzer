"""Download public history only. Keep original archive hashes for each settlement month."""
import json
from datetime import date
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from runpy import run_path
import sys

h4 = run_path(str(Path(__file__).with_name("h4-okx-data.py")))
api, millis = h4["api"], h4["millis"]
assets = "BTC ETH BNB XRP DOGE ADA".split()
start, end = millis(date(2023, 1, 1)), millis(date(2023, 9, 18))
directory = Path(sys.argv[1])
directory.mkdir(parents=True, exist_ok=True)


def collect(asset):
    family = asset + "-USDT"
    payload = {}
    for name, symbol, bar in [("swap", family + "-SWAP", "4H"), ("spot", family, "1Dutc")]:
        step = h4["DAY"] if name == "spot" else 4 * h4["HOUR"]
        rows = {}
        for row in h4["paginate"]("market/history-candles", symbol, end + step,
                                  lambda r: int(r[0]), 300, bar=bar):
            t = int(row[0])
            if t < start:
                break
            if row[-1] != "1":
                raise ValueError((symbol, t))
            rows[t] = list(map(float, row[1:5]))
            if t == start:
                break
        payload[name] = rows
    payload["rates"], payload["archives"] = {}, {}
    month0 = date(2023, 2, 1)
    groups = api("public/market-data-history", module=3, instType="SWAP",
                 instFamilyList=family, dateAggrType="monthly",
                 begin=millis(month0, h4["CHINA"]), end=millis(date(2023, 9, 1), h4["CHINA"]))
    files = {f["filename"]: f["url"] for group in groups for detail in group["details"]
             for f in detail["groupDetails"] if detail["instFamily"] == family}
    for month in h4["months"](month0, date(2023, 9, 1)):
        url = files[f"{family}-SWAP-fundingrates-{month:%Y-%m}.zip"]
        if not url.startswith("https://static.okx.com/"):
            raise ValueError(url)
        _, key, metadata, rates = h4["read_funding_file"](((family, month), url))
        payload["archives"][key] = metadata
        payload["rates"].update(rates)
    print(asset, {k: len(v) for k, v in payload.items()}, flush=True)
    (directory / (asset + ".json")).write_text(json.dumps(payload, sort_keys=True), encoding="utf8")


with ThreadPoolExecutor(max_workers=4) as pool:
    list(pool.map(collect, assets))
