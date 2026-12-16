"""Fetch MOEX ISS dividend adjustment (`IMOEXDIV`), spot benchmarks (`GLDRUB_TOM`,
`CNYRUB_TOM`, `IMOEX`), and 10-minute `10:10 MSK` execution candles for the 4 perpetuals
on H13c holdout (`2024-07-01..2026-11-30`).

Per `docs/research/h13c-protocol.md`, no returns or strategy P&L are computed here.
Raw JSON snapshots are cached under `tmp/h13c/` with SHA-256 hashes in `tmp/h13c/manifest.json`.
"""

from __future__ import annotations

import concurrent.futures
import json
import sys
import time
from pathlib import Path
from typing import Any

from h13 import build_forts_calendar
from h13_data import DATED_SERIES as H13_DATED_SERIES, PERPETUALS
from h13a import is_new_week
from h13b_data import fetch_10m_pair, fetch_paginated_history, write_json_hashed

DEV_START = "2023-01-03"
HOLDOUT_START = "2024-07-01"
END_DATE = "2026-11-30"

EXTRA_SERIES: dict[str, tuple[str, str]] = {
    "IMOEXDIV": ("history/engines/stock/markets/index/securities/IMOEXDIV.json", "2023-11-01"),
    "IMOEX": ("history/engines/stock/markets/index/securities/IMOEX.json", "2023-11-01"),
    "GLDRUB_TOM": ("history/engines/currency/markets/selt/boards/cets/securities/GLDRUB_TOM.json", "2023-07-01"),
    "CNYRUB_TOM": ("history/engines/currency/markets/selt/boards/cets/securities/CNYRUB_TOM.json", "2022-12-01"),
}


def collect_holdout_perp_pairs(h13_dir: Path) -> list[tuple[str, str]]:
    perps = json.loads((h13_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13_DATED_SERIES
    }
    calendar = build_forts_calendar(series_data, perps)
    h_idx = next(i for i, d in enumerate(calendar) if d >= HOLDOUT_START)

    pairs: list[tuple[str, str]] = []
    for t in range(h_idx, len(calendar)):
        if is_new_week(calendar, t, h_idx):
            dt = calendar[t]
            for sec in PERPETUALS:
                pairs.append((sec, dt))
    return sorted(pairs)


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13c")
    h13_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tmp/h13")
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "devStart": DEV_START,
        "holdoutStart": HOLDOUT_START,
        "endDate": END_DATE,
        "fetchedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": [],
    }

    print("Fetching IMOEXDIV, IMOEX, GLDRUB_TOM, CNYRUB_TOM from MOEX ISS...")
    extra_data: dict[str, Any] = {}
    for name, (ep, start_dt) in EXTRA_SERIES.items():
        extra_data[name] = fetch_paginated_history(ep, start_dt, END_DATE)
        print(f"  {name}: {len(extra_data[name]['data'])} rows")
    manifest["files"].append(write_json_hashed(out_dir / "extra_series.json", extra_data))

    pairs = collect_holdout_perp_pairs(h13_dir)
    print(f"Fetching 10-min execution candles for {len(pairs)} perpetual (secid, date) pairs on holdout...")
    intraday_perps: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        futs = [pool.submit(fetch_10m_pair, p) for p in pairs]
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            secid, dt, summary = fut.result()
            intraday_perps[f"{secid}|{dt}"] = summary
            done += 1
            if done % 150 == 0 or done == len(pairs):
                print(f"  10m progress: {done}/{len(pairs)}")
    ok_n = sum(1 for v in intraday_perps.values() if v.get("execPrice") is not None)
    print(f"  10m perpetual execution prices resolved: {ok_n}/{len(pairs)}")
    manifest["files"].append(write_json_hashed(out_dir / "intraday_perps_holdout_10m.json", intraday_perps))

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved manifest to {manifest_path}")


if __name__ == "__main__":
    main()
