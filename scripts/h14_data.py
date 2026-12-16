"""Fetch 13-year MOEX ISS daily history (2014-01-01..2026-11-30) for H14:
- MCFTRR (MOEX Russia Net Total Return Index, Russian residents — after 13% div tax)
- RGBITR (MOEX Russian Government Bond OFZ Total Return Index — coupons reinvested)
- RUGBITR10Y (MOEX 10Y OFZ Total Return Index — diagnostic)
- GLDRUB_TOM (MOEX CETS Spot Gold in RUB/gram)
- MOEXREPO (2014-2019) + RUSFAR (2018-2026) money-market rates

Per `docs/research/h14-protocol.md`, no returns or strategy P&L are computed here.
Raw JSON snapshots are cached under `tmp/h14/` with SHA-256 hashes in `tmp/h14/manifest.json`.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from h13b_data import fetch_paginated_history, write_json_hashed

WARMUP_START = "2014-01-01"
DEV_START = "2015-01-05"
HOLDOUT_START = "2021-01-04"
END_DATE = "2026-11-30"

SERIES_ENDPOINTS: dict[str, tuple[str, str, str]] = {
    "MCFTRR": ("history/engines/stock/markets/index/securities/MCFTRR.json", "2014-01-01", END_DATE),
    "RGBITR": ("history/engines/stock/markets/index/securities/RGBITR.json", "2014-01-01", END_DATE),
    "RUGBITR10Y": ("history/engines/stock/markets/index/securities/RUGBITR10Y.json", "2014-01-01", END_DATE),
    "GLDRUB_TOM": ("history/engines/currency/markets/selt/boards/cets/securities/GLDRUB_TOM.json", "2014-01-01", END_DATE),
    "MOEXREPO": ("history/engines/stock/markets/index/securities/MOEXREPO.json", "2014-01-01", "2019-12-31"),
    "RUSFAR": ("history/engines/stock/markets/index/securities/RUSFAR.json", "2018-01-01", END_DATE),
}


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h14")
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "warmupStart": WARMUP_START,
        "devStart": DEV_START,
        "holdoutStart": HOLDOUT_START,
        "endDate": END_DATE,
        "fetchedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": [],
    }

    print("Fetching 2014-2026 MOEX ISS series for H14...")
    for name, (ep, s_dt, e_dt) in SERIES_ENDPOINTS.items():
        block = fetch_paginated_history(ep, s_dt, e_dt)
        print(f"  {name}: {len(block['data'])} rows")
        manifest["files"].append(write_json_hashed(out_dir / f"{name}.json", block))

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved manifest to {manifest_path}")


if __name__ == "__main__":
    main()
