"""Read only the first snapshot of each requested contract, never substitute a different maturity."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
from runpy import run_path
import sys
import tarfile
from urllib.parse import urlsplit

from h10_catalog import ASSETS, DAY, EXPIRIES, api, instrument, ms, symbol

request = run_path(str(Path(__file__).with_name("h3-okx-data.py")))["request"]
STEP = 14400000


def snapshot(stream, inst, day):
    with tarfile.open(fileobj=stream, mode="r|gz") as archive:
        for member in archive:
            if not member.isfile() or Path(member.name).name != f"{inst}-L2orderbook-400lv-{day}.data":
                continue
            line = archive.extractfile(member).readline(2**20)
            row = json.loads(line)
            if row["instId"] != inst or row["action"] != "snapshot" or not 0 <= int(row["ts"])-ms(day) < 1000:
                raise ValueError(f"Invalid initial snapshot {inst} on {day}")
            return dict(sha256=hashlib.sha256(line).hexdigest(), book=row)
    raise ValueError(f"Missing {inst} on {day}")


def archive_name(asset, day, future):
    return symbol(asset, future)+("-futureschain" if future else "")+f"-L2orderbook-400lv-{day}.tar.gz"


def marks(inst, expiry):
    start, end = ms(expiry-21*DAY), ms(expiry-DAY)
    rows = {}
    cursor = end
    while cursor > start:
        page = api("market/history-mark-price-candles", instId=inst, after=cursor, bar="4H", limit=100)
        if not page or int(page[-1][0]) >= cursor:
            raise ValueError(f"mark history incomplete {inst}")
        for r in page:
            t = int(r[0])
            if t < start:
                continue
            if r[-1] != "1" or t in rows or not 0 < float(r[3]) <= float(r[2]) < float("inf"):
                raise ValueError(f"invalid mark {inst} {t}")
            rows[t] = float(r[2])
        cursor = int(page[-1][0])
    if sorted(rows) != list(range(start, end, STEP)):
        raise ValueError(f"mark gaps {inst}")
    return rows


def collect(root, files, asset, expiry, kind):
    inst = instrument(asset, expiry)
    path = root/f"{inst}-{kind}.json"
    if path.exists():
        return
    if kind == "marks":
        result = marks(inst, expiry)
    else:
        day = expiry-(21 if kind.startswith("open") else 1)*DAY
        future = kind.endswith("Future")
        name = archive_name(asset, day, future)
        url = files[name]
        if urlsplit(url).hostname != "static.okx.com" or not url.endswith("/"+name):
            raise ValueError(name)
        target = inst if future else symbol(asset, False)
        result = request(url, lambda stream: snapshot(stream, target, day))
        result["url"] = url
    path.write_text(json.dumps(result), encoding="utf8")
    print(inst, kind, flush=True)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    files = json.loads((root/"catalog.json").read_bytes())
    with ThreadPoolExecutor(4) as pool:
        tasks = [pool.submit(collect, root, files, a, d, kind)
                 for d in EXPIRIES for a in ASSETS
                 for kind in ("marks", "openSpot", "openFuture", "closeSpot", "closeFuture")]
        for task in tasks:
            task.result()
