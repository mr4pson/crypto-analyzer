"""Expand H20 universe with spot benchmarks and 2026 bars."""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import h12_data as h

ROOT=Path("tmp/h22")
MONTHS=h.MONTHS+[f"2026-{i:02}" for i in range(1,12)]
EXCLUDE=set("ADAUSDT BCHUSDT BNBUSDT DOTUSDT LTCUSDT XRPUSDT".split())
BENCH=["BTCUSDT","ETHUSDT"]


def listing(s):
    p=ROOT/(s+".json")
    if not p.exists():
        archive=h.listing(h.prefix(s,"spot"))
        p.write_text(json.dumps([m for m in MONTHS if h.key(s,"spot",m) in archive]))
    return json.loads(p.read_bytes())


def fetch(pair):
    s,m=pair
    h.cache(ROOT/"spot",h.key(s,"spot",m))


def run():
    (ROOT/"spot").mkdir(exist_ok=True,parents=True)
    data=json.loads(Path("docs/research/h20-results.json").read_bytes())
    syms=sorted(s for s,v in data["universe"].items() if v["status"]=="included" and s not in EXCLUDE)
    old=json.loads(Path("tmp/h20/catalog.json").read_bytes())
    with ThreadPoolExecutor(12) as pool:
        catalog=dict(zip(syms+BENCH,pool.map(listing,syms+BENCH)))
        for s in syms:
            catalog[s]=old[s]+[m for m in catalog[s] if m.startswith("2026")]
        (ROOT/"catalog.json").write_text(json.dumps(catalog))
        tasks=[(s,m) for s,ms in catalog.items() for m in ms if s in BENCH or m.startswith("2026")]
        print(len(tasks),flush=True)
        for i,_ in enumerate(pool.map(fetch,tasks)):
            if i%500==0:print(i,flush=True)


if __name__=="__main__":
    run()
