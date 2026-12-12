"""New 102-window holdout. Never overwrite the original H8 tape."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

from h8_data import ASSETS, DAY, ROUTES, fetch

START = 1672531200000
END = START+102*14*DAY
FIRST = START-120*DAY

if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(fetch, root, a, k, FIRST, END) for a in ASSETS for k in ROUTES
                if not (root/f"{a}-{k}.json").exists()]
        for job in jobs:
            job.result()
