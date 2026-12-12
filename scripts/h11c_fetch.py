"""Cache the fixed ETHUSDT reconstruction and overlap dates alongside H11b."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import sys

from h11_data import get
from h11b_fetch import trade_name

ETH = "ETHUSDT"
REBUILD = 73
DAYS = [date(2021, 1, 1)+timedelta(days=i) for i in range(REBUILD+14)]


def fetch(root, day):
    file = root/trade_name(ETH, day)
    if not file.exists():
        raw = get(f"https://public.bybit.com/trading/{ETH}/{file.name}")
        if not raw.startswith(b"\x1f\x8b"):
            raise ValueError(file.name)
        tmp = file.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(file)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda day: fetch(root, day), DAYS))
    print(len(DAYS), "files available")
