"""Cache the H11 daily files using bounded, persistent HTTPS connections."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
from pathlib import Path
import sys
from threading import local
from time import sleep

from h11_data import DAYS, KINDS, key

SYMBOLS = ("BTCUSDT", "ETHUSDT")
state = local()


def download(name):
    for attempt in range(5):
        if not getattr(state, "conn", None):
            state.conn = HTTPSConnection("data.binance.vision", timeout=30)
        try:
            state.conn.request("GET", "/"+name)
            response = state.conn.getresponse()
            raw = response.read()
            if response.status == 200 and raw:
                return raw
            raise OSError(f"{name}: HTTP {response.status}")
        except (OSError, HTTPException):
            state.conn.close()
            state.conn = None
            if attempt == 4:
                raise
            sleep(2**attempt)


def cache(root, name):
    archive = root/Path(name).name
    checksum = root/(archive.name+".CHECKSUM")
    expected = checksum.read_bytes() if checksum.exists() else download(name+".CHECKSUM")
    raw = archive.read_bytes() if archive.exists() else download(name)
    if sha256(raw).hexdigest() != expected.decode().split()[0]:
        raise ValueError("Checksum mismatch "+name)
    if not archive.exists():
        archive.write_bytes(raw)
    if not checksum.exists():
        checksum.write_bytes(expected)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    root.mkdir(exist_ok=True, parents=True)
    names = [key(s, k, d) for d in DAYS for s in SYMBOLS for k in KINDS]
    with ThreadPoolExecutor(10) as pool:
        for i, _ in enumerate(pool.map(lambda name: cache(root, name), names), 1):
            if i % 500 == 0 or i == len(names):
                print(i, "verified", flush=True)
