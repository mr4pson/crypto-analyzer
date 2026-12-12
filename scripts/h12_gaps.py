"""Reconcile the specific known zero-trade candle, independently of signals."""
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from h11a_fetch import cache
from h11a_gaps import rows
from h12_data import ROOT, START, HOUR

BEGIN = 1730145600000  # 2024-10-28 20:00 UTC
SLOT = (BEGIN-START)//HOUR


def recover(stream):
    previous = None
    prices, turnover = [], Decimal(0)
    for row in stream:
        t, idx = int(row[5]), int(row[0])
        if t >= BEGIN:
            if previous is None or previous[0]+1 != idx or previous[1] > t:
                return None
            if t >= BEGIN+HOUR:
                if not prices:
                    return None
                return list(map(float, (prices[0], max(prices), prices[-1], turnover)))
            price, qty = Decimal(row[1]), Decimal(row[2])
            if not (price.is_finite() and qty.is_finite() and price > 0 and qty > 0):
                return None
            prices.append(price)
            turnover += price*qty
        previous = idx, t
    return None


def resolve(symbol):
    folder = ROOT/"gaps"
    name = f"data/futures/um/daily/aggTrades/{symbol}/{symbol}-aggTrades-2024-10-28.zip"
    try:
        cache(folder, name)
    except OSError as exc:
        if not str(exc).endswith("HTTP 404"):
            raise
        return dict(bar=None, unavailable=str(exc))
    path = folder/Path(name).name
    return dict(sha256=sha256(path.read_bytes()).hexdigest(), bar=recover(rows(path)))


if __name__ == "__main__":
    (ROOT/"gaps").mkdir(exist_ok=True)
    selected = json.loads((ROOT/"universe.json").read_bytes())["selected"]
    symbols = [s for s, c in selected.items() if "2024-10" in c["spot"]]
    with ThreadPoolExecutor(4) as pool:
        checks = dict(zip(symbols, pool.map(resolve, symbols)))
    (ROOT/"gaps.json").write_text(json.dumps(checks, indent=2))
    print(sum(bool(v["bar"]) for v in checks.values()), "of", len(checks), "confirmed")
