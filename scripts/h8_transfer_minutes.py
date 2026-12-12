"""Post-run execution diagnostics for the frozen H8-R schedule."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import sys

from audit_minutes import collect
from h8_transfer import FIRST, END, load, flows


def analyze(root, report, cache):
    data, hashes, _ = load(root, FIRST, END)
    if hashes != report["sha256"]:
        raise ValueError("Changed transfer series")
    trades = report["trades"]
    keys = sorted({(a, t) for _, s, e, y, x, *_ in trades for a in (y, x) for t in (s, e)})
    cache.mkdir(parents=True, exist_ok=True)

    def get(key):
        asset, stamp = key
        file = cache/f"{asset}-{stamp}.json"
        if not file.exists():
            _, result = collect(key)
            file.write_text(json.dumps(result))
        return f"{asset}/{stamp}", json.loads(file.read_bytes())

    with ThreadPoolExecutor(4) as pool:
        prices = dict(pool.map(get, keys))
    for a, t in keys:
        if prices[f"{a}/{t}"]["opens"][0] != data[a]["perp"][t][0]:
            raise ValueError(f"minute mismatch {a} {t}")
    report["minuteDigest"] = sha256(json.dumps(prices, sort_keys=True).encode()).hexdigest()
    report["minuteWindows"] = len(prices)
    for name, cost in [("normal", 10), ("stress", 20)]:
        report[name]["delayed"] = {str(m): flows(data, trades, cost, prices, m)[0] for m in (1, 5)}
    return report


if __name__ == "__main__":
    output = analyze(Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_bytes()), Path(sys.argv[3]))
    Path(sys.argv[4]).write_text(json.dumps(output, indent=2, allow_nan=False)+"\n", encoding="utf8")
    print(output["minuteWindows"], output["stress"]["delayed"])
