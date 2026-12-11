"""Collect public OKX cash-and-carry research inputs, without account credentials."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
import math
from pathlib import Path
from threading import Lock
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from zipfile import ZipFile

HOUR = 3_600_000
DAY = 24 * HOUR
BASE = "https://www.okx.com/api/v5/"
ASSETS = ("BTC", "ETH")
CHINA = timezone(timedelta(hours=8))
API_LOCK = Lock()
NEXT_REQUEST = 0.0


def millis(day, zone=timezone.utc):
    return int(datetime.combine(day, datetime.min.time(), zone).timestamp() * 1000)


def instant(value):
    return datetime.fromtimestamp(value / 1000, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def get(url, *, throttled=False):
    global NEXT_REQUEST
    for attempt in range(5):
        if throttled:
            with API_LOCK:
                time.sleep(max(0, NEXT_REQUEST - time.monotonic()))
                NEXT_REQUEST = time.monotonic() + 0.23
        try:
            headers = {"User-Agent": "crypto-analyzer-research/1"}
            with urlopen(Request(url, headers=headers), timeout=45) as response:
                data = response.read()
        except OSError:
            if attempt == 4:
                raise
        else:
            if not throttled:
                return data
            result = json.loads(data)
            if result["code"] == "0":
                return result["data"]
            if result["code"] != "50011" or attempt == 4:
                raise ValueError(f"OKX {result['code']} for {url}: {result['msg']}")
        time.sleep(2 ** attempt)
    raise RuntimeError("exhausted HTTP retries")


def api(route, **params):
    return get(BASE + route + "?" + urlencode(params), throttled=True)


def paginate(route, instrument, until, timestamp, limit, **params):
    cursor = until
    while page := api(route, instId=instrument, limit=limit, after=cursor, **params):
        stamps = [timestamp(row) for row in page]
        if any(a <= b for a, b in zip(stamps, stamps[1:])) or stamps[0] >= cursor:
            raise ValueError(f"non-descending or overlapping OKX page for {instrument} {route}")
        yield from page
        cursor = stamps[-1]


def prices(instrument, end, mark=False):
    step, bar, limit = (4 * HOUR, "4H", 100) if mark else (DAY, "1Dutc", 300)
    route = "market/history-mark-price-candles" if mark else "market/history-candles"
    # Keep the entry/exit day open at the terminal boundary in the trade series.
    until = end if mark else end + DAY
    rows = {}
    for row in paginate(route, instrument, until, lambda r: int(r[0]), limit, bar=bar):
        ts, opening, high, low, close = int(row[0]), *map(float, row[1:5])
        if len(row) != (6 if mark else 9) or ts % step or row[-1] != "1":
            raise ValueError(f"unexpected candle shape, alignment or confirmation for {instrument}: {row}")
        if not (0 < low <= min(opening, close) <= max(opening, close) <= high < math.inf):
            raise ValueError(f"invalid OHLC for {instrument}: {row}")
        rows[ts] = [opening, high, low, close]
    print(f"{instrument} {bar}{' mark' if mark else ''}: {len(rows)}", flush=True)
    return rows


def months(first, last):
    index = first.year * 12 + first.month - 1
    while (month := date(index // 12, index % 12 + 1, 1)) <= last:
        yield month
        index += 1


def archive_files(first, last):
    files = {}
    labels = list(months(first, last))
    for offset in range(0, len(labels), 10):
        group = labels[offset:offset + 10]
        payload = api("public/market-data-history", module=3, instType="SWAP",
                      instFamilyList="BTC-USDT,ETH-USDT", dateAggrType="monthly",
                      begin=millis(group[0], CHINA), end=millis(group[-1], CHINA))
        for entry in payload:
            for detail in entry["details"]:
                for file in detail["groupDetails"]:
                    family = detail["instFamily"]
                    month = datetime.fromtimestamp(int(file["dateTs"]) / 1000, CHINA).date()
                    url = file["url"]
                    key = (family, month)
                    if (key in files or month not in group or urlsplit(url).hostname != "static.okx.com"
                            or file["filename"] != f"{family}-SWAP-fundingrates-{month:%Y-%m}.zip"):
                        raise ValueError(f"unexpected funding archive {file}")
                    files[key] = url
    return files


def read_funding_file(entry):
    (family, month), url = entry
    data = get(url)
    with ZipFile(io.BytesIO(data)) as archive:
        member, = archive.namelist()
        if member != f"{family}-SWAP-fundingrates-{month:%Y-%m}.csv":
            raise ValueError(f"unexpected funding file name {member}")
        with archive.open(member) as stream:
            table = csv.DictReader(io.TextIOWrapper(stream, encoding="utf-8-sig"))
            if table.fieldnames != ["instrument_name", "funding_rate", "funding_time"]:
                raise ValueError(f"unexpected funding columns in {member}: {table.fieldnames}")
            rates = {}
            for row in table:
                stamp, rate = int(row["funding_time"]), float(row["funding_rate"])
                source_day = datetime.fromtimestamp(stamp / 1000, CHINA).date()
                if (source_day.replace(day=1) != month or row["instrument_name"] != family + "-SWAP"
                        or stamp in rates or not math.isfinite(rate)):
                    raise ValueError(f"invalid funding row in {member}: {row}")
                rates[stamp] = rate
    return family, str(month), {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "rows": len(rates)}, rates


def recent_funding(family, end):
    records = {}
    for row in paginate("public/funding-rate-history", family+"-SWAP", end,
                        lambda r: int(r["fundingTime"]), 400):
        # Use only the settled value. Expose any missing realized rate, even when the estimate exists.
        ts = int(row["fundingTime"])
        realized = float(row["realizedRate"]) if row["realizedRate"] else None
        predicted = float(row["fundingRate"]) if row["fundingRate"] else None
        if row["instId"] != family + "-SWAP" or any(value is not None and not math.isfinite(value)
                                                   for value in (realized, predicted)):
            raise ValueError(f"invalid recent funding row: {row}")
        records[ts] = [realized, predicted]
    return records


def collect(end_day):
    end = millis(end_day)
    payload = {"end": str(end_day), "markets": {}}
    with ThreadPoolExecutor(max_workers=8) as pool:
        future = {}
        for asset in ASSETS:
            family = asset + "-USDT"
            future[family] = {
                "spot": pool.submit(prices, family, end),
                "perp": pool.submit(prices, family+"-SWAP", end),
                "mark": pool.submit(prices, family+"-SWAP", end, True),
                "recent": pool.submit(recent_funding, family, end),
                "instrument": pool.submit(api, "public/instruments", instType="SWAP", instId=family+"-SWAP"),
            }
        discovered = archive_files(date(2019, 11, 1), end_day)
        funding = {}
        for family, month, meta, rates in pool.map(read_funding_file, sorted(discovered.items())):
            files, values = funding.setdefault(family, ({}, {}))
            if values.keys() & rates.keys():
                raise ValueError(f"overlapping monthly funding records for {family} {month}")
            files[month] = meta
            values.update(rates)
        for family, jobs in future.items():
            market = {kind: job.result() for kind, job in jobs.items()}
            instrument, = market["instrument"]
            if instrument["ctType"] != "linear" or instrument["settleCcy"] != "USDT":
                raise ValueError(f"unexpected contract type for {family}")
            market["instrument"] = {name: instrument[name] for name in
                                    ("instId", "listTime", "ctType", "settleCcy", "ctVal", "ctMult")}
            market["archives"], market["archiveRates"] = funding[family]
            payload["markets"][family] = market
    return payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("end", type=date.fromisoformat, help="exclusive UTC date, also used for terminal open prices")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    payload = collect(args.end)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
