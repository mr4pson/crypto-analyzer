"""Freeze Binance monthly archive coverage and verify SHA256s."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import h12_data as h

ROOT=Path("tmp/h20")


def inspect(sym):
    p=ROOT/(sym+".json")
    if not p.exists():
        keys=h.listing(h.prefix(sym,"spot"))
        months=[m for m in h.MONTHS if h.key(sym,"spot",m) in keys]
        p.write_text(json.dumps(months))
    return json.loads(p.read_bytes())


def fetch(pair):
    sym,m=pair
    name=h.key(sym,"spot",m)
    dest=ROOT/"spot"
    for suffix in ("",".CHECKSUM"):
        src=Path("tmp/h12/spot")/(Path(name).name+suffix)
        if src.exists() and not (dest/src.name).exists():
            (dest/src.name).write_bytes(src.read_bytes())
    h.cache(dest,name)


def run():
    syms=h.candidates(h.catalog(None))
    (ROOT/"spot").mkdir(exist_ok=True,parents=True)
    with ThreadPoolExecutor(12) as pool:
        catalog=dict(zip(syms,pool.map(inspect,syms)))
        tasks=[(s,m) for m in h.MONTHS for s,ms in catalog.items() if h.MONTHS[0] in ms and m in ms]
        (ROOT/"catalog.json").write_text(json.dumps(catalog))
        print(len(syms),len(tasks),flush=True)
        for i,_ in enumerate(pool.map(fetch,tasks)):
            if i%500==0: print(i,flush=True)


if __name__=="__main__":
    run()
