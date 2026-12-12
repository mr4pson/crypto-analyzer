"""Bybit H11d: full OI and only the prespecified daily trade samples."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
import sys

from h11_data import get
from h11b_depth import STEP, SYMBOLS, page, timestamp
from h11b_fetch import trade_name

FIRST, END = date(2023, 1, 1), date(2025, 1, 1)
START_MS, END_MS = timestamp(2023), timestamp(2025)
QUARTERS = {date(y, m, 15): (date(y+(m == 11), (m+1) % 12+1, 1)-date(y, m-1, 1)).days
            for y in (2023, 2024) for m in (2, 5, 8, 11)}


def chunks():
    for start in range(START_MS, END_MS, 200*STEP):
        yield start, min(200, (END_MS-start)//STEP)


def archive(root, symbol, day):
    name = trade_name(symbol, day) if day else ""
    file = root/(name or symbol+".html")
    if file.exists():
        return
    raw = get(f"https://public.bybit.com/trading/{symbol}/{name}")
    if name and not raw.startswith(b"\x1f\x8b"):
        raise ValueError(name)
    tmp = file.with_suffix(".part")
    tmp.write_bytes(raw)
    tmp.replace(file)


def download(root):
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as trades, ThreadPoolExecutor(6) as oi:
        files = [trades.submit(archive, root, s, d) for s in SYMBOLS for d in [None, *QUARTERS]]
        requests = [oi.submit(page, root, s, "open-interest", start, n)
                    for start, n in chunks() for s in SYMBOLS]
        for future in files:
            future.result()
        print("Trade samples and catalogues available", flush=True)
        for i, future in enumerate(requests, 1):
            future.result()
            if i % 500 == 0 or i == len(requests):
                print(i, "OI pages checked", flush=True)


if __name__ == "__main__":
    download(Path(sys.argv[1]))
