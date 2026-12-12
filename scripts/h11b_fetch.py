"""Collect the fixed period only after the depth gate."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

from h11b_depth import KINDS, SYMBOLS, STEP, audit, page, timestamp
from h11_data import get

START, END = timestamp(2021), timestamp(2023)
DATES = ("2021-01-15", "2022-12-15")


def pages(symbol, kind):
    limit = 200 if kind == "open-interest" else 1000
    for start in range(START, END, limit*STEP):
        yield symbol, kind, start, min(limit, (END-start)//STEP)


def trade_name(symbol, day):
    return f"{symbol}{day}.csv.gz"


def download(root):
    if any(audit(root)["failedQuarters"].values()):
        raise ValueError("Bybit depth gate failed")
    todo = [args for s in SYMBOLS for k in KINDS for args in pages(s, k)]

    def save(args):
        page(root, *args)

    with ThreadPoolExecutor(6) as pool:
        for i, _ in enumerate(pool.map(save, todo), 1):
            if i % 500 == 0 or i == len(todo):
                print(i, "validated responses", flush=True)
    for symbol in SYMBOLS:
        for day in DATES:
            file = root/trade_name(symbol, day)
            if not file.exists():
                file.write_bytes(get(f"https://public.bybit.com/trading/{symbol}/{file.name}"))


if __name__ == "__main__":
    download(Path(sys.argv[1]))
