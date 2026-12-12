"""Timestamp-only Binance USDT-M archive inventory. Cache summaries, not price series."""
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from runpy import run_path
import sys
from urllib.parse import urlencode
import xml.etree.ElementTree as ET
from zipfile import ZipFile

from h8_data import ASSETS, DAY

FIRST = date(2023, 1, 1)
END = date(2026, 12, 1)
GET = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]
BUCKET = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?"
CDN = "https://data.binance.vision/data/futures/um/"


def ms(d):
    return (d-date(1970, 1, 1)).days*DAY


def dates(start, end):
    return [start+timedelta(days=i) for i in range((end-start).days)]


def minute_grid(raw, first, last):
    stamps = set()
    for row in raw.splitlines():
        t = row.partition(b",")[0]
        if t == b"open_time":
            continue
        value = int(t)
        if not first <= value < last or value % 60000 or value in stamps:
            raise ValueError(f"Invalid minute timestamp {value}")
        stamps.add(value)
    return dict(count=len(stamps), missing=sorted(set(range(first, last, 60000))-stamps))


def minute(asset, d):
    month = d.isoformat()[:7]
    symbol = asset+"USDT"
    file = f"{symbol}-1m-{month}"
    url = CDN+f"monthly/klines/{symbol}/1m/{file}.zip"
    data = GET(url)
    with ZipFile(io.BytesIO(data)) as archive:
        content = archive.read(file+".csv")
    stop = (d+timedelta(days=32)).replace(day=1)
    return dict(url=url, sha256=hashlib.sha256(data).hexdigest(),
                **minute_grid(content, ms(d), ms(stop)))


def catalog(asset, kind):
    prefix = f"data/futures/um/daily/{kind}/{asset}USDT/"
    query = {"prefix": prefix}
    files = set()
    while True:
        root = ET.fromstring(GET(BUCKET+urlencode(query, safe="/")))
        keys = [item.text for item in root.findall("{*}Contents/{*}Key")]
        for key in keys:
            if key.endswith(".zip"):
                files.add(date.fromisoformat(key[-14:-4]))
        if root.findtext("{*}IsTruncated") != "true":
            break
        if not keys or keys[-1] <= query.get("marker", ""):
            raise ValueError("archive pagination stalled")
        query["marker"] = keys[-1]
    expected = set(dates(FIRST, END))
    covered = sorted(files & expected)
    return dict(first=str(covered[0]) if covered else None, last=str(covered[-1]) if covered else None,
                count=len(covered), missing=[str(d) for d in sorted(expected-files)])


def metadata(asset):
    # The best-quote daily and monthly catalogues do not necessarily cover the same dates.
    symbol = asset+"USDT"
    prefix = f"data/futures/um/monthly/bookTicker/{symbol}/"
    tree = ET.fromstring(GET(BUCKET+urlencode({"prefix": prefix}, safe="/")))
    if tree.findtext("{*}IsTruncated") != "false":
        raise ValueError("unexpected pagination in monthly catalogue")
    months = sorted(x.text[-11:-4] for x in tree.findall("{*}Contents/{*}Key")
                    if x.text.endswith(".zip") and FIRST.isoformat()[:7] <= x.text[-11:-4] < END.isoformat()[:7])
    d = END-timedelta(days=1)
    url = CDN+f"daily/bookDepth/{symbol}/{symbol}-bookDepth-{d}.zip"
    data = GET(url)
    with ZipFile(io.BytesIO(data)) as archive:
        rows = archive.read(archive.namelist()[0]).splitlines()
    if rows[0] != b"timestamp,percentage,depth,notional":
        raise ValueError("unexpected bookDepth columns")
    buckets = sorted({float(r.split(b",")[1]) for r in rows[1:]})
    return dict(tickerMonths=months, depthSample=url, depthPercentage=buckets, rows=len(rows)-1,
                sha256=hashlib.sha256(data).hexdigest())


def delivery_inventory():
    # Distinguish instrument folders from actual common bid/ask history.
    def prefixes(prefix):
        tree = ET.fromstring(GET(BUCKET+urlencode(dict(prefix=prefix, delimiter="/"), safe="/")))
        if tree.findtext("{*}IsTruncated") != "false":
            raise ValueError("unexpected pagination in delivery catalogue")
        return [x.text.split("/")[-2] for x in tree.findall("{*}CommonPrefixes/{*}Prefix") if x.text != prefix]

    paths = ["data/spot/"+period+"/" for period in ("daily", "monthly")]
    paths += [f"data/futures/um/{kind}/{asset}USDT_" for asset in ("BTC", "ETH")
              for kind in ("monthly/klines", "daily/bookTicker", "monthly/bookTicker", "daily/bookDepth")]
    with ThreadPoolExecutor(4) as pool:
        return dict(zip(paths, pool.map(prefixes, paths)))


def collect(job):
    root, asset, key = job
    path = root/f"{asset}-{key}.json"
    if path.exists():
        return
    try:
        record = metadata(asset) if key == "metadata" else (
            minute(asset, key) if isinstance(key, date) else catalog(asset, key))
        path.write_text(json.dumps(record), encoding="utf8")
    except Exception as exc:
        print(asset, key, type(exc).__name__, str(exc)[:100], flush=True)
        raise


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    keys = ["metadata", "bookTicker", "bookDepth"]+[d for d in dates(FIRST, END) if d.day == 1]
    if not (root/"delivery.json").exists():
        (root/"delivery.json").write_text(json.dumps(delivery_inventory()), encoding="utf8")
    with ThreadPoolExecutor(6) as pool:
        jobs = [pool.submit(collect, (root, a, k)) for k in keys for a in ASSETS]
        for job in jobs:
            job.result()
    print(len(jobs), "archive summaries")
