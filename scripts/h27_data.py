"""Cache the first UTC hour of OKX L2 and the overlapping UTC+8 trades."""
from datetime import date
from pathlib import Path
from runpy import run_path
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import tarfile

api = run_path(str(Path(__file__).with_name('h3-okx-data.py')))
ROOT = Path('tmp/h27')
DATES = [date(2026,12,i) for i in range(1,8)]
JOBS = [(s,d) for s in api['INSTRUMENTS'] for d in DATES]


def fetch(job):
    symbol, day = job
    label = str(day)
    target = ROOT/f'{symbol}-{label}.gz'
    entry = manifest[f'{symbol}-L2orderbook-400lv-{label}.tar.gz']
    if not target.exists():
        def consume(response):
            partial = target.with_suffix('.partial')
            with tarfile.open(fileobj=response,mode='r|gz') as archive, gzip.open(partial,'wb',compresslevel=1) as out:
                obj = archive.next()
                assert Path(obj.name).name == entry['filename'][:-7]+'.data'
                end = api['millis'](day)+3600000
                for line in archive.extractfile(obj):
                    out.write(line)
                    if int(json.loads(line)['ts']) >= end:
                        break
                else:
                    raise ValueError('incomplete L2 hour')
            partial.replace(target)
        api['request'](entry['url'],consume)
    api['download'](ROOT,manifest[f'{symbol}-trades-{label}.zip'])


if __name__ == '__main__':
    ROOT.mkdir(exist_ok=True,parents=True)
    file = ROOT/'manifest.json'
    if not file.exists():
        manifest = {}
        for module in [4,1]:
            entries = api['inventory'](module,DATES[0],DATES[-1])
            print(module,len(entries),flush=True)
            for entry in entries.values():
                manifest[entry['filename']] = entry
        file.write_text(json.dumps(manifest,indent=2))
    manifest = json.loads(file.read_bytes())
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(fetch,JOBS))
