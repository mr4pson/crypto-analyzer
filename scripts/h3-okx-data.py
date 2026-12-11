"""Read the public OKX L2 catalog and download the H3 replay sample."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

DAY = timedelta(days=1)
UTC = timezone.utc
CHINA = timezone(timedelta(hours=8))
INSTRUMENTS = ("BTC-USDT", "ETH-USDT")
SAMPLE = tuple(map(date.fromisoformat, ("2025-11-03", "2026-11-24", "2026-11-27", "2026-11-29")))
API = "https://www.okx.com/api/v5/public/market-data-history"
HEADERS = {"User-Agent": "crypto-analyzer-research/1"}


def request(url, consume):
    for attempt in range(4):
        try:
            with urlopen(Request(url, headers=HEADERS), timeout=90) as response:
                return consume(response)
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 ** attempt)


def millis(day, tz=UTC):
    return int(datetime.combine(day, datetime.min.time(), tz).timestamp() * 1000)


def inventory(module, first, last):
    files = {}
    zone = CHINA if module == 1 else UTC
    for day_offset in range(0, (last - first).days + 1, 10):
        start = first + day_offset * DAY
        end = min(last, start + 9 * DAY)
        params = {"module": module, "instType": "SPOT", "instIdList": ",".join(INSTRUMENTS),
                  "dateAggrType": "daily", "begin": millis(start, zone), "end": millis(end, zone)}
        for attempt in range(4):
            payload = request(API + "?" + urlencode(params), json.load)
            time.sleep(0.46)
            if payload["code"] != "50011":
                break
            time.sleep(2 ** attempt)
        if payload["code"] != "0":
            raise RuntimeError(payload)
        for section in payload["data"]:
            for inst in section["details"]:
                symbol = inst["instId"]
                for file in inst["groupDetails"]:
                    label = datetime.fromtimestamp(int(file["dateTs"]) / 1000, zone).date()
                    key = (symbol, label)
                    if (not start <= label <= end or key in files or symbol not in INSTRUMENTS
                            or urlsplit(file["url"]).hostname != "static.okx.com"):
                        raise ValueError(f"unexpected OKX archive: {symbol}, {label}, {file['filename']}")
                    files[key] = file
    return files


def audit(folder):
    result = {}
    last = date(2026, 11, 30)
    for module, start in ((4, date(2022, 12, 1)), (5, date(2025, 10, 1))):
        catalog = inventory(module, start, last)
        result[str(module)] = {}
        for symbol in INSTRUMENTS:
            days = sorted(day for (inst, day) in catalog if inst == symbol)
            first, final = days[0], days[-1]
            missing = sorted({first + DAY * i for i in range((final - first).days + 1)} - set(days))
            result[str(module)][symbol] = {
                "scannedFrom": str(start), "scannedThrough": str(last), "first": str(first), "last": str(final),
                "days": len(days), "missing": list(map(str, missing)),
            }
        print(module, json.dumps(result[str(module)]), flush=True)
    (folder / "inventory.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")


def download(folder, entry):
    file = folder / entry["filename"]
    if file.exists():
        return
    partial = file.with_suffix(file.suffix + ".partial")

    def consume(response):
        with partial.open("wb") as stream:
            shutil.copyfileobj(response, stream, length=1024 * 1024)

    request(entry["url"], consume)
    partial.replace(file)
    print(f"cached {file.name}", flush=True)


def samples(folder):
    manifest = {}
    for day in SAMPLE:
        requests = [(4, day, day), (1, day, day + DAY)]
        for module, start, end in requests:
            files = inventory(module, start, end)
            for symbol in INSTRUMENTS:
                for step in range((end - start).days + 1):
                    label = start + step * DAY
                    entry = files[symbol, label]
                    expected = (f"{symbol}-L2orderbook-400lv-{label}.tar.gz" if module == 4
                                else f"{symbol}-trades-{label}.zip")
                    if entry["filename"] != expected:
                        raise ValueError(f"unexpected archive name {entry['filename']}")
                    manifest[expected] = entry
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda entry: download(folder, entry), manifest.values()))
    (folder / "sample-files.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("audit", "sample"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    (audit if args.mode == "audit" else samples)(args.folder)


if __name__ == "__main__":
    main()
