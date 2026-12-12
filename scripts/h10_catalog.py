"""OKX H10 matched USD books. Catalogue and contract clocks only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
from runpy import run_path
import sys
from urllib.parse import urlsplit

h4 = run_path(str(Path(__file__).with_name("h4-okx-data.py")))
api, ms = h4["api"], h4["millis"]
DAY = timedelta(days=1)
ASSETS = ("BTC", "ETH")
EXPIRIES = tuple(map(date.fromisoformat, ("2026-09-25", "2026-10-30", "2026-11-27")))
BEGIN = date(2026, 6, 16)
END = date(2026, 11, 30)


def symbol(a, future):
    return a+("-USD_UM" if future else "-USDC")


def instrument(asset, expiry):
    return symbol(asset, True)+"-"+expiry.strftime("%y%m%d")


def catalogue(start, future):
    end = min(start+9*DAY, END)
    names = [symbol(a, future) for a in ASSETS]
    key = "instFamily" if future else "instId"
    data = api("public/market-data-history", module=4, instType="FUTURES" if future else "SPOT",
               dateAggrType="daily", begin=ms(start), end=ms(end), **{key+"List": ",".join(names)})
    result = {}
    for group in data:
        for item in group["details"]:
            name = item[key]
            for entry in item["groupDetails"]:
                d = datetime.fromtimestamp(int(entry["dateTs"])/1000, timezone.utc).date()
                path = name+("-futureschain" if future else "")+f"-L2orderbook-400lv-{d}.tar.gz"
                if (not start <= d <= end or name not in names or path != entry["filename"]
                        or urlsplit(entry["url"]).hostname != "static.okx.com" or path in result):
                    raise ValueError(path)
                result[path] = entry["url"]
    return result


def metadata(folder):
    instruments = api("public/instruments", instType="FUTURES")
    result = {}
    for a in ASSETS:
        fam = symbol(a, True)
        spec = next(row for row in instruments if row["instFamily"] == fam)
        history = api("public/delivery-exercise-history", instType="FUTURES", instFamily=fam, limit=100)
        result[a] = dict(example={k: spec[k] for k in ("instId", "ctVal", "ctValCcy", "ctMult", "ctType",
                         "lotSz", "minSz", "tickSz", "settleCcy", "lever")},
                         deliveries={v["insId"]: int(r["ts"]) for r in history for v in r["details"]})
    (folder/"spec.json").write_text(json.dumps(result, indent=2))


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    # The public delivery endpoint rolls off older expiries. Replay the dated snapshot by default.
    if "--refresh-spec" in sys.argv:
        metadata(root)
    else:
        frozen = Path(__file__).resolve().parents[1]/"docs/research/h10-spec.json"
        (root/"spec.json").write_bytes(frozen.read_bytes())
    files = {}
    with ThreadPoolExecutor(3) as pool:
        jobs = [pool.submit(catalogue, BEGIN+i*DAY, f) for i in range(0, (END-BEGIN).days+1, 10)
                for f in (True, False)]
        for job in jobs:
            files.update(job.result())
    (root/"catalog.json").write_text(json.dumps(files, indent=2, sort_keys=True))
    for asset in ASSETS:
        for future in (True, False):
            print(symbol(asset, future), sum(k.startswith(symbol(asset, future)+"-") for k in files))
