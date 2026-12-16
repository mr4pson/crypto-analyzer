"""Hydromancer Hyperliquid Reservoir (CC BY 4.0), public snapshots only."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.request import urlopen
import json
import hashlib

REV="62c3c9408a9bcac3de26227aa2d14018480ea4d8"
BASE="https://huggingface.co/"
NAME="datasets/Hydromancer/hyperliquid-reservoir"
DATES=("2026-01-01","2026-04-01","2026-07-01")
ROOT=Path("tmp/h21")


def download(x):
    path=ROOT/Path(x["path"]).name
    if not path.exists():
        with urlopen(BASE+NAME+"/resolve/"+REV+"/"+x["path"],timeout=70) as stream:
            raw=stream.read()
    else:
        raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=x["lfs"]["oid"]:
        raise ValueError(path.name)
    if not path.exists():
        path.write_bytes(raw)
    return path.name,x["lfs"]["oid"]


def run():
    ROOT.mkdir(exist_ok=True,parents=True)
    with urlopen(BASE+"api/"+NAME+"/tree/"+REV+"/snapshots",timeout=30) as f:
        files=[x for x in json.load(f) if x["path"].endswith(tuple(d+".parquet" for d in DATES))]
    assert len(files)==6
    with ThreadPoolExecutor(3) as pool:
        hashes=dict(pool.map(download,files))
    (ROOT/"hashes.json").write_text(json.dumps(hashes))


if __name__=="__main__":
    run()
