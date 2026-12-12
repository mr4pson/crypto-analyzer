"""Binance historical universe from monthly keys, never today's exchangeInfo."""
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from pathlib import Path
import re
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from h11_data import S3, get
from h11a_fetch import cache

ROOT = Path("tmp/h12")
HOUR = 3600000
START, END = 1704067200000, 1767225600000
FUNDS = "data/futures/um/monthly/fundingRate/"
MONTHS = ["2023-12"]+[f"{y}-{m:02}" for y in (2024, 2025) for m in range(1, 13)]
KINDS = ("funding", "spot", "perp", "mark")
EXCLUDED = {"BTC", "ETH", "USDC", "BUSD", "TUSD", "USDP", "FDUSD", "DAI", "USDS"}


def prefix(symbol, kind):
    if kind == "funding":
        return FUNDS+symbol+"/"
    base = "spot" if kind == "spot" else "futures/um"
    folder = "markPriceKlines" if kind == "mark" else "klines"
    return f"data/{base}/monthly/{folder}/{symbol}/1h/"


def key(symbol, kind, month):
    tag = "fundingRate" if kind == "funding" else "1h"
    return prefix(symbol, kind)+f"{symbol}-{tag}-{month}.zip"


def listing(folder, begin="", end=""):
    marker = folder+begin
    keys = set()
    while True:
        raw = get(S3+urlencode(dict(prefix=folder, marker=marker)))
        page = ET.fromstring(raw)
        entries = page.findall("{*}Contents")
        for item in entries:
            name = item.findtext("{*}Key")
            if end and name >= folder+end:
                return keys
            if int(item.findtext("{*}Size")) > 0:
                keys.add(name)
        if page.findtext("{*}IsTruncated") == "false":
            return keys
        last = entries[-1].findtext("{*}Key")
        if last <= marker:
            raise ValueError("Stalled S3 listing")
        marker = last


def candidates(keys):
    symbols = {name[len(FUNDS):].split("/")[0] for name in keys if name.endswith("-2023-12.zip")}
    eligible = [s for s in symbols if s.endswith("USDT") and "_" not in s and s[:-4] not in EXCLUDED
                and not re.match(r"^(?:1000+|1M)", s) and key(s, "funding", MONTHS[0]) in keys]
    return sorted(eligible, key=lambda s: sha256(("H12/"+s).encode()).digest())


def catalog(pool):
    path = ROOT/"funding-list.json"
    if not path.exists():
        cuts = ["", "A", "C", "F", "I", "M", "P", "S", "T", "W", ""]
        batches = [pool.submit(listing, FUNDS, lo, hi) for lo, hi in zip(cuts, cuts[1:])]
        keys = set().union(*(job.result() for job in batches))
        path.write_text(json.dumps(sorted(keys)))
    return set(json.loads(path.read_bytes()))


def stamp(value):
    t = int(value)
    return t//1000 if t >= 10**15 else t


def rows(symbol, kind, month):
    path = ROOT/kind/Path(key(symbol, kind, month)).name
    data = path.read_bytes()
    if sha256(data).hexdigest() != path.with_name(path.name+".CHECKSUM").read_text().split()[0]:
        raise ValueError(f"Checksum mismatch: {path}")
    with ZipFile(BytesIO(data)) as archive:
        name, = archive.namelist()
        with archive.open(name) as stream:
            for r in csv.reader(TextIOWrapper(stream, encoding="utf-8-sig")):
                if r[0] not in ("open_time", "calc_time"):
                    yield r


def candidate(symbol, funding):
    calendars = {}
    for kind in KINDS:
        keys = funding if kind == "funding" else listing(prefix(symbol, kind))
        months = [m for m in MONTHS if key(symbol, kind, m) in keys]
        if MONTHS[0] not in months:
            return f"no December {kind}"
        if any(key(symbol, kind, m)+".CHECKSUM" not in keys for m in months):
            raise ValueError("Missing checksums "+symbol+" "+kind)
        cache(ROOT/kind, key(symbol, kind, MONTHS[0]))
        marks = [stamp(r[0]) for r in rows(symbol, kind, MONTHS[0])]
        if not any(START-(8 if kind == "funding" else 1)*HOUR <= t < START for t in marks):
            return f"inactive December {kind}"
        calendars[kind] = months
    return calendars


def download():
    for kind in KINDS:
        (ROOT/kind).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(10) as pool:
        path = ROOT/"universe.json"
        if not path.exists():
            funding = catalog(pool)
            ordered = candidates(funding)
            selected, skipped = {}, {}
            for i in range(0, len(ordered), 10):
                jobs = {s: pool.submit(candidate, s, funding) for s in ordered[i:i+10]}
                for s, job in jobs.items():
                    result = job.result()
                    if isinstance(result, str):
                        skipped[s] = result
                    else:
                        selected[s] = result
                    if len(selected) == 32:
                        break
                if len(selected) == 32:
                    break
            if len(selected) != 32:
                raise ValueError(f"Only {len(selected)} of {len(ordered)} markets available")
            path.write_text(json.dumps(dict(ordered=ordered, skipped=skipped, selected=selected), indent=2))
        selected = json.loads(path.read_bytes())["selected"]
        print("Frozen cohort", list(selected), flush=True)
        jobs = [pool.submit(cache, ROOT/k, key(s, k, m)) for s, c in selected.items()
                for k, months in c.items() for m in months]
        for i, job in enumerate(jobs, 1):
            job.result()
            if i % 500 == 0 or i == len(jobs):
                print(i, "verified", flush=True)


if __name__ == "__main__":
    download()
