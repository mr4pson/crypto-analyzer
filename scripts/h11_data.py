"""Coverage only. No returns or signal calibration."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from io import BytesIO, TextIOWrapper
import json
from math import isfinite
from pathlib import Path
from runpy import run_path
import sys
from urllib.parse import urlencode
from xml.etree import ElementTree as ET
from zipfile import ZipFile

get = run_path(str(Path(__file__).with_name("h4-okx-data.py")))["get"]
S3 = "https://s3-ap-northeast-1.amazonaws.com/data.binance.vision?"
BASE = "https://data.binance.vision/"
FIRST, END = date(2023, 1, 1), date(2026, 12, 1)
DAYS = [FIRST+timedelta(days=i) for i in range((END-FIRST).days)]
KINDS = ("metrics", "klines")
STEP = 300000


def prefix(symbol, kind):
    return f"data/futures/um/daily/{kind}/{symbol}/" + ("5m/" if kind == "klines" else "")


def key(symbol, kind, day):
    tag = "5m" if kind == "klines" else kind
    return prefix(symbol, kind)+f"{symbol}-{tag}-{day}.zip"


def listing(symbol, kind):
    marker = key(symbol, kind, FIRST)[:-4]
    keys = set()
    while True:
        page = ET.fromstring(get(S3+urlencode(dict(prefix=prefix(symbol, kind), marker=marker))))
        batch = [item.findtext("{*}Key") for item in page.findall("{*}Contents")]
        keys.update(item.findtext("{*}Key") for item in page.findall("{*}Contents")
                    if int(item.findtext("{*}Size")) > 0)
        if page.findtext("{*}IsTruncated") == "false" or batch[-1] >= key(symbol, kind, END):
            return keys
        if batch[-1] <= marker:
            raise ValueError("Non-advancing archive listing")
        marker = batch[-1]


def slots(rows, symbol, kind, day, *, include_rows=False):
    start = int(datetime.combine(day, datetime.min.time(), timezone.utc).timestamp())*1000
    counts = Counter()
    good = {}
    invalid = 0
    for row in rows:
        if row[0] == ("create_time" if kind == "metrics" else "open_time"):
            continue
        if kind == "metrics":
            stamp = int(datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())*1000
            ok = row[1] == symbol
            values = [float(row[2] or "nan")]
        else:
            stamp = int(row[0])
            ok = int(row[6]) == stamp+STEP-1
            values = list(map(float, row[1:6]))
        counts[stamp] += 1
        if (ok and start <= stamp < start+288*STEP and stamp % STEP == 0
                and all(isfinite(x) and x > 0 for x in values)):
            good[stamp] = row
        else:
            invalid += 1
    unique = {(t-start)//STEP: row for t, row in good.items() if counts[t] == 1}
    valid = unique if include_rows else set(unique)
    return valid, dict(invalid=invalid, duplicates=sum(n-1 for n in counts.values()), valid=len(valid))


def inspect(root, symbol, kind, day):
    name = key(symbol, kind, day)
    file = root/Path(name).name
    check = root/(file.name+".CHECKSUM")
    if not check.exists():
        check.write_bytes(get(BASE+name+".CHECKSUM"))
    raw = file.read_bytes() if file.exists() else get(BASE+name)
    digest = sha256(raw).hexdigest()
    if digest != check.read_text().split()[0]:
        raise ValueError("Checksum mismatch "+name)
    if not file.exists():
        file.write_bytes(raw)
    with ZipFile(BytesIO(raw)) as archive:
        member, = archive.namelist()
        with archive.open(member) as stream:
            valid, stats = slots(csv.reader(TextIOWrapper(stream, encoding="utf-8-sig")), symbol, kind, day)
    return valid, dict(stats, sha256=digest)


def aligned(oi, bars):
    return len(oi & {t+1 for t in bars} & set(range(1, 288)))


def audit(root, symbol, pool):
    catalogs = dict(zip(KINDS, pool.map(lambda kind: listing(symbol, kind), KINDS)))
    missing = {}
    jobs = {}
    for day in DAYS:
        absent = [name for k in KINDS for name in (key(symbol, k, day), key(symbol, k, day)+".CHECKSUM")
                  if name not in catalogs[k]]
        if absent:
            missing[str(day)] = absent
        elif day.day == 15:
            jobs[str(day)] = [pool.submit(inspect, root, symbol, k, day) for k in KINDS]
    sample = {}
    for day, (a, b) in jobs.items():
        oi, metrics = a.result()
        bars, klines = b.result()
        sample[day] = dict(metrics=metrics, klines=klines, aligned=aligned(oi, bars))
    total = 287*sum(d.day == 15 for d in DAYS)
    matched = sum(row["aligned"] for row in sample.values())
    complete = len(DAYS)-len(missing)
    return dict(days=len(DAYS), complete=complete, matched=matched, expected=total,
                eligible=complete >= .99*len(DAYS) and matched >= .99*total, missing=missing, sample=sample)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(exist_ok=True, parents=True)
    with ThreadPoolExecutor(6) as pool:
        report = {s: audit(root, s, pool) for s in ("BTCUSDT", "ETHUSDT")}
    Path(sys.argv[2]).write_text(json.dumps(report, indent=2)+"\n")
    for symbol, result in report.items():
        print(symbol, {k: v for k, v in result.items() if not isinstance(v, dict)})
