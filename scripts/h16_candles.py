"""Supplement H16 with separate ISS candle evidence. Never fill settlement fields."""
from pathlib import Path
import hashlib
import json
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor

from h16 import OUT, write

BASE = "https://iss.moex.com/iss/engines/futures/markets/forts/securities/"
CODES = ["BRV0","GDU0","GDZ0","SVU0","SVZ0","SiU0","SiZ0","MXU0","MXZ0",
         "SVZ6_2016","SVZ6","MXH2"]


def check(code):
    if code.startswith("SVZ6"):
        start,end = "2016-09-09","2016-09-21"
    elif code=="MXH2":
        start,end = "2022-02-25","2022-03-25"
    else:
        start,end = "2020-09-10","2020-09-16"
    url = f"{BASE}{code}/candles.json?interval=24&from={start}&till={end}&iss.meta=off"
    path = OUT / f"candles-{code}.json"
    if not path.exists():
        with urlopen(url,timeout=25) as response:
            raw = response.read()
        json.loads(raw)["candles"]
        path.write_bytes(raw)
    raw = path.read_bytes()
    b = json.loads(raw)["candles"]
    observations = {}
    for row in b["data"]:
        data = dict(zip(b["columns"],row,strict=True))
        dt = data["begin"][:10]
        if not start<=dt<=end or dt in observations:
            raise ValueError((code,dt))
        observations[dt] = [data[k] for k in ("open","high","low","close","volume")]
    return code,dict(url=url,sha256=hashlib.sha256(raw).hexdigest(),ohlcv=observations)


def run():
    OUT.mkdir(exist_ok=True,parents=True)
    with ThreadPoolExecutor(4) as pool:
        results = dict(pool.map(check,CODES))
    write(Path("docs/research/h16-candles.json"),results)


if __name__=="__main__":
    run()
