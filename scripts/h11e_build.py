"""Reduce completed gzip downloads to verified, resumable daily checkpoints."""
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
import csv
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import sys
from time import monotonic, sleep

from h11b_depth import timestamp
from h11c import build
from h11e_fetch import ROOT, SAMPLE, SYMBOLS, DAYS, trade_name

REFERENCE = json.loads(Path("docs/research/h11d.json").read_bytes())


def seal(file, payload):
    data = json.dumps(payload, separators=(",", ":"), default=str).encode()
    temp = file.with_suffix(".part")
    temp.write_bytes(sha256(data).hexdigest().encode()+b"\n"+data)
    temp.replace(file)


def read(file):
    digest, data = file.read_bytes().split(b"\n", 1)
    if sha256(data).hexdigest().encode() != digest:
        raise ValueError("Damaged checkpoint "+file.name)
    return json.loads(data)


def process(symbol, day):
    name = trade_name(symbol, day)
    ref = REFERENCE[symbol]["samples"].get(str(day))
    source = (SAMPLE if ref else ROOT/"raw")/name
    dest = ROOT/"days"/(name+".json")
    expected = ref["sha256"] if ref else source.with_suffix(".sha256").read_text()
    with source.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    if expected != digest:
        raise ValueError("Archive checksum mismatch "+name)
    with gzip.open(source, "rt", encoding="utf-8-sig", newline="") as stream:
        bars, stats = build(csv.reader(stream), timestamp(day.year, day.month, day.day)//1000,
                            symbol, boundaries=True)
    if ref and any(stats[k] != ref[k] for k in ("trades", "empty", "reverse", "maxGapSeconds")):
        raise ValueError("Changed H11d sample "+name)
    payload = dict(symbol=symbol, day=str(day), sha256=digest, size=source.stat().st_size,
                   stats=stats, bars=bars)
    seal(dest, payload)
    verified = read(dest)
    if verified["stats"] != stats or len(verified["bars"]) != 288:
        raise ValueError("Invalid checkpoint "+name)
    # Discard only the temporary compressed file created by this task.
    if not ref and source.resolve().parent == (ROOT/"raw").resolve() and not source.is_symlink():
        source.unlink()
    return stats["trades"]


def main():
    out = ROOT/"days"
    out.mkdir(parents=True, exist_ok=True)
    missing = {trade_name(s, d): (s, d) for d in DAYS for s in SYMBOLS
               if not (out/(trade_name(s, d)+".json")).exists()}
    active, errors = {}, {}
    last = monotonic()
    with ProcessPoolExecutor(8) as pool:
        while active or missing:
            if len(active) < 12:
                ready = {p.name for p in (ROOT/"raw").glob("*.gz")}
                ready.update(p.name for p in SAMPLE.glob("*.gz"))
                for name in sorted(ready.intersection(missing), key=lambda n: n[7:]):
                    active[pool.submit(process, *missing.pop(name))] = name
                    if len(active) == 16:
                        break
            if not active:
                if "--watch" not in sys.argv or monotonic()-last > 300:
                    break
                sleep(3)
                continue
            done, _ = wait(active, return_when=FIRST_COMPLETED)
            last = monotonic()
            for job in done:
                name = active.pop(job)
                if job.exception():
                    errors[name] = repr(job.exception())
                    print(name, errors[name], flush=True)
                    (ROOT/"failures.json").write_text(json.dumps(errors, indent=2))
    if missing or errors:
        sys.exit(f"{len(missing)} unavailable, {len(errors)} invalid")
    print("All daily checkpoints available")


if __name__ == "__main__":
    main()
