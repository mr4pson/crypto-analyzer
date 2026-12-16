"""Retrieve only public historical archive files for the two paired screens."""
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import h12_data as h

h.ROOT = Path('tmp/h25')
DATES = '210625 210924 211231 220325 220624 220930 221230 230331 230630 230929 231229 240329 240628 240927 241227 250328 250627 250926 251226 260327 260626 260925'.split()
ASSETS = ['BTCUSDT','ETHUSDT']


def window(d):
    end = datetime.strptime(d,'%y%m%d').replace(hour=4,tzinfo=timezone.utc)-timedelta(days=1)
    start = end-timedelta(days=80)
    months = sorted({(start+timedelta(days=i)).strftime('%Y-%m') for i in range(81)})
    return int(start.timestamp()*1000), int(end.timestamp()*1000), months


def tasks():
    for d in DATES:
        for s in ASSETS:
            for m in window(d)[2]:
                for kind in h.KINDS:
                    yield s,kind,m
                for kind in ['perp','mark']:
                    yield s+'_'+d,kind,m


def fetch(job):
    s,k,m = job
    key = h.key(s,k,m)
    dest = h.ROOT/k
    dest.mkdir(exist_ok=True,parents=True)
    if k=='spot':
        for suffix in ('','.CHECKSUM'):
            src = Path('tmp/h22/spot')/(Path(key).name+suffix)
            if src.exists() and not (dest/src.name).exists():
                (dest/src.name).write_bytes(src.read_bytes())
    try:
        h.cache(dest,key)
    except OSError as e:
        print(key, e, flush=True)
        return 1
    return 0


if __name__ == '__main__':
    jobs = sorted(set(tasks()))
    with ThreadPoolExecutor(12) as pool:
        errors = sum(pool.map(fetch,jobs))
    print(len(jobs), errors)
    assert not errors
