"""Resumable daily Bybit downloads for the frozen H11e universe."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta
from hashlib import sha256
from http.client import HTTPSConnection, HTTPException
import json
from pathlib import Path
import shutil
import sys
from threading import local
from time import sleep

from h11b_fetch import trade_name
from h11d_fetch import FIRST, END, SYMBOLS

ROOT = Path("tmp/h11e")
SAMPLE = Path("tmp/h11d")
DAYS = [FIRST+timedelta(days=i) for i in range((END-FIRST).days)]
state = local()


def fetch(symbol, day):
    name = trade_name(symbol, day)
    raw = ROOT/"raw"/name
    if (ROOT/"days"/(name+".json")).exists() or (SAMPLE/name).exists() or raw.exists():
        return
    tmp = raw.with_suffix(".part")
    for attempt in range(6):
        if shutil.disk_usage(ROOT).free < 15_000_000_000:
            raise RuntimeError("Less than 15 GB free")
        if not getattr(state, "conn", None):
            state.conn = HTTPSConnection("public.bybit.com", timeout=90)
        try:
            state.conn.request("GET", f"/trading/{symbol}/{name}", headers={"User-Agent": "crypto-analyzer-research/1"})
            response = state.conn.getresponse()
            if response.status in (401, 403, 451):
                raise RuntimeError(f"{name}: HTTP {response.status} {response.read(240)!r}")
            if response.status != 200:
                raise OSError(f"{name}: HTTP {response.status}")
            length = response.length
            digest = sha256()
            with tmp.open("wb") as file:
                while block := response.read(1024*1024):
                    digest.update(block)
                    file.write(block)
            if length is not None and length != tmp.stat().st_size:
                raise OSError("Incomplete response")
            with tmp.open("rb") as file:
                if file.read(2) != b"\x1f\x8b":
                    raise OSError("Unexpected archive format")
            raw.with_suffix(".sha256").write_text(digest.hexdigest())
            tmp.replace(raw)
            return
        except (OSError, HTTPException):
            state.conn.close()
            state.conn = None
            if attempt == 5:
                raise
            sleep(2**attempt)


def main():
    (ROOT/"raw").mkdir(parents=True, exist_ok=True)
    errors = {}
    with ThreadPoolExecutor(6) as pool:
        tasks = {pool.submit(fetch, s, d): trade_name(s, d) for d in DAYS for s in SYMBOLS}
        for i, job in enumerate(as_completed(tasks), 1):
            try:
                job.result()
            except RuntimeError:
                for future in tasks:
                    future.cancel()
                raise
            except (OSError, HTTPException) as exc:
                errors[tasks[job]] = str(exc)
            if i % 25 == 0 or i == len(tasks):
                print(i, "of", len(tasks), "failed", len(errors), flush=True)
    if errors:
        sys.exit(json.dumps(errors))


if __name__ == "__main__":
    main()
