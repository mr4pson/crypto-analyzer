"""Cache public first-of-month liquidation samples and spot minute bars."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from datetime import date
import gzip
from h11a_fetch import cache
from h11_data import get

ROOT = Path('tmp/h28')
DAYS = [date(y,m,1) for y in [2025,2026] for m in range(1,13) if (y,m)>=(2025,3)]
SYMS = [s+'USDT' for s in 'BTC ETH SOL XRP DOGE BNB LINK ADA AVAX DOT'.split()]


def key(d,s):
    return f'data/spot/daily/klines/{s}/1m/{s}-1m-{d}.zip'


def fetch(task):
    d,s = task
    if s:
        cache(ROOT,key(d,s))
    else:
        path = ROOT/f'{d}.csv.gz'
        if not path.exists():
            raw = get(f'https://datasets.tardis.dev/v1/bybit/liquidations/{d:%Y/%m/%d}/PERPETUALS.csv.gz')
            assert gzip.decompress(raw).startswith(b'exchange,symbol,timestamp,local_timestamp')
            path.write_bytes(raw)


if __name__=='__main__':
    ROOT.mkdir(exist_ok=True,parents=True)
    with ThreadPoolExecutor(8) as pool:
        jobs = [(d,s) for s in ['']+SYMS for d in DAYS]
        list(pool.map(fetch,jobs))
        print(len(jobs),'files')
