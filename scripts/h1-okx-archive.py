"""Aggregate official OKX all-spot minute archives into a UTC daily research tape."""

import argparse
from concurrent.futures import ProcessPoolExecutor
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile

DAY = dt.timedelta(days=1)
MINUTE = 60_000
DAY_MS = 1_440 * MINUTE
OKX_OFFSET = 480 * MINUTE
API = "https://www.okx.com/api/v5/public/market-data-history"


def days(start, end):
    while start < end:
        yield start
        start += DAY


def timestamp(day):
    return (day - dt.date(1970, 1, 1)).days * DAY_MS


def request(url, consume):
    for attempt in range(4):
        try:
            headers = {"User-Agent": "crypto-analyzer-research/1"}
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as response:
                return consume(response)
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def archive_urls(start, end):
    archives = {}
    for offset in range(0, (end - start).days + 1, 10):
        begin = start + offset * DAY
        last = min(end, begin + 9 * DAY)
        params = {"module": 2, "instType": "SPOT", "instIdList": "ANY", "dateAggrType": "daily",
                  "begin": timestamp(begin) - OKX_OFFSET, "end": timestamp(last) - OKX_OFFSET}
        payload = request(API + "?" + urllib.parse.urlencode(params), json.load)
        if payload["code"] != "0":
            raise ValueError(payload)
        for item in payload["data"]:
            for detail in item["details"]:
                for file in detail["groupDetails"]:
                    instant = int(file["dateTs"]) + OKX_OFFSET
                    if instant % DAY_MS:
                        raise ValueError(f"unexpected archive timestamp: {file}")
                    label = dt.date(1970, 1, 1) + (instant // DAY_MS) * DAY
                    if label in archives or urllib.parse.urlsplit(file["url"]).hostname != "static.okx.com":
                        raise ValueError(f"unexpected archive manifest: {file}")
                    archives[label] = file["url"]
    missing = sorted(set(days(start, end + DAY)) - archives.keys())
    if missing:
        raise ValueError("missing OKX archives: " + ", ".join(map(str, missing)))
    return archives


def merge(target, source):
    if not target:
        return source.copy()
    if source[0] < target[0]:
        target[0:2] = source[0:2]
    if source[2] > target[2]:
        target[2:4] = source[2:4]
    target[4] += source[4]
    return target


def aggregate(stream, label):
    columns = stream.readline().decode("utf-8-sig").strip().split(",")
    expected = ["instrument_name", "open", "high", "low", "close", "vol",
                "vol_ccy", "vol_quote", "open_time", "confirm"]
    if columns != expected:
        raise ValueError(f"{label}: unexpected CSV header {columns}")
    asian_start = timestamp(label) - OKX_OFFSET
    buckets = {}
    for line in stream:
        fields = line.split(b",")
        if len(fields) != len(columns):
            raise ValueError(f"{label}: malformed archive row")
        symbol = fields[0]
        if not symbol.endswith(b"-USDT"):
            continue
        if fields[7] in (b"None", b""):
            if fields[5] in (b"0", b"None", b""):
                continue
            raise ValueError(f"{label}: missing OKX vol_quote for {symbol.decode('ascii')}")
        turnover = float(fields[7])
        if not math.isfinite(turnover) or turnover < 0:
            raise ValueError(f"{label}: invalid quote volume")
        if not turnover:
            continue
        millis, opening, closing = int(fields[8]), float(fields[1]), float(fields[4])
        if (not asian_start <= millis < asian_start + DAY_MS or millis % MINUTE
                or not all(math.isfinite(price) and price > 0 for price in (opening, closing))):
            raise ValueError(f"{label}: invalid trading candle")
        markets = buckets.setdefault(millis // DAY_MS, {})
        prev = markets.get(symbol)
        if prev is None:
            markets[symbol] = [millis, opening, millis, closing, turnover]
        else:
            merge(prev, [millis, opening, millis, closing, turnover])
    if not buckets:
        raise ValueError(f"{label}: empty all-spot archive")
    return {str(day): {symbol.decode("ascii"): bar for symbol, bar in markets.items()}
            for day, markets in buckets.items()}


def cache_archive(label, url, directory):
    path = directory / f"{label}.json"
    if path.exists():
        with path.open(encoding="utf-8") as source:
            cached = json.load(source)
        if cached["url"] == url:
            return cached
    with tempfile.TemporaryFile(dir=directory) as downloaded:
        def download(response):
            downloaded.seek(0)
            downloaded.truncate()
            digest = hashlib.sha256()
            while block := response.read(1024 * 1024):
                digest.update(block)
                downloaded.write(block)
            return digest.hexdigest()

        digest = request(url, download)
        with zipfile.ZipFile(downloaded) as archive:
            entries = archive.namelist()
            if len(entries) != 1 or not entries[0].lower().endswith(".csv"):
                raise ValueError(f"{label}: expected one CSV")
            with archive.open(entries[0]) as stream:
                bars = aggregate(stream, label)
    record = {"url": url, "sha256": digest, "bars": bars}
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, encoding="utf-8", delete=False) as output:
        json.dump(record, output, separators=(",", ":"))
        partial = Path(output.name)
    partial.replace(path)
    print(f"cached {label}", file=sys.stderr, flush=True)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("start", type=dt.date.fromisoformat)
    parser.add_argument("end", type=dt.date.fromisoformat, help="exclusive UTC date")
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--cache", type=Path, default=Path("tmp/h1-okx-archives"))
    parser.add_argument("--inventory-only", action="store_true")
    parser.add_argument("--inventory", type=Path, help="reuse a previously downloaded OKX manifest")
    args = parser.parse_args()
    if args.start >= args.end:
        parser.error("start must precede end")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    labels = list(days(args.start, args.end + DAY))
    if args.inventory:
        inventory = json.loads(args.inventory.read_text(encoding="utf-8"))
        urls = {label: inventory[label.isoformat()] for label in labels}
        if any(urllib.parse.urlsplit(url).hostname != "static.okx.com" for url in urls.values()):
            parser.error("inventory must point to static.okx.com")
    else:
        urls = archive_urls(args.start, args.end)
    if args.inventory_only:
        args.output.write_text(json.dumps({str(day): urls[day] for day in sorted(urls)}, indent=2), encoding="utf-8")
        return
    args.cache.mkdir(parents=True, exist_ok=True)

    partial = args.output.with_suffix(args.output.suffix + ".partial")
    with ProcessPoolExecutor(max_workers=args.jobs) as pool, partial.open("w", encoding="utf-8") as output:
        records = pool.map(cache_archive, labels, (urls[label] for label in labels), [args.cache] * len(labels))
        first_label, first = labels[0], next(records)
        for second_label, second in zip(labels[1:], records, strict=True):
            open_time = timestamp(first_label)
            key = str(open_time // DAY_MS)
            left = first["bars"].get(key, {})
            right = second["bars"].get(key, {})
            if not left or not right:
                raise ValueError(f"{first_label}: missing trading data in one archive segment")
            combined = {symbol: merge(left.get(symbol), right[symbol]) if symbol in right else left[symbol]
                        for symbol in sorted(left.keys() | right.keys())}
            line = {"openTime": open_time, "markets": combined,
                    "archives": [[first_label.isoformat(), first["sha256"]], [second_label.isoformat(), second["sha256"]]]}
            output.write(json.dumps(line, separators=(",", ":")) + "\n")
            first_label, first = second_label, second
    partial.replace(args.output)


if __name__ == "__main__":
    main()
