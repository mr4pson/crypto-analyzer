"""Fetch raw MOEX ISS daily history and metadata for the H13 FORTS data audit.

No return calculations or trading logic happen here: raw JSON snapshots are
cached under `tmp/h13/` with SHA-256 hashes recorded in `tmp/h13/manifest.json`.
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

START_DATE = "2020-01-01"
END_DATE = "2026-11-30"
BASE_URL = "https://iss.moex.com/iss"

MONTH_CODES = ["F", "G", "H", "J", "K", "M", "N", "Q", "U", "V", "X", "Z"]
QUARTER_CODES = ["H", "M", "U", "Z"]

DATED_SERIES: dict[str, dict[str, Any]] = {
    "BR": {"prefix": "BR", "months": MONTH_CODES, "asset_class": "energy", "quote_ccy": "USD"},
    "NG": {"prefix": "NG", "months": MONTH_CODES, "asset_class": "energy", "quote_ccy": "USD"},
    "GOLD": {"prefix": "GD", "months": QUARTER_CODES, "asset_class": "metals", "quote_ccy": "USD"},
    "SILV": {"prefix": "SV", "months": QUARTER_CODES, "asset_class": "metals", "quote_ccy": "USD"},
    "Si": {"prefix": "Si", "months": QUARTER_CODES, "asset_class": "fx", "quote_ccy": "RUB"},
    "CNY": {"prefix": "CR", "months": QUARTER_CODES, "asset_class": "fx", "quote_ccy": "RUB"},
    "MIX": {"prefix": "MX", "months": QUARTER_CODES, "asset_class": "equity_index", "quote_ccy": "RUB"},
}

PERPETUALS = ["GLDRUBF", "USDRUBF", "CNYRUBF", "IMOEXF"]

BENCHMARKS = {
    "RUSFAR": "history/engines/stock/markets/index/securities/RUSFAR.json",
    "LQDT": "history/engines/stock/markets/shares/boards/tqtf/securities/LQDT.json",
}

SPOT_CHECK_DATES = [
    "2020-06-15",
    "2021-06-15",
    "2022-06-15",
    "2023-06-15",
    "2024-06-14",
    "2025-06-16",
    "2026-06-15",
]


def fetch_json(url: str, retries: int = 4) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": "crypto-analyzer-h13/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            last_err = err
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def fetch_paginated_history(endpoint: str, start_date: str = START_DATE, end_date: str = END_DATE) -> dict[str, Any]:
    columns: list[str] = []
    rows: list[list[Any]] = []
    start = 0
    while True:
        qs = urllib.parse.urlencode(
            {"from": start_date, "till": end_date, "start": start, "iss.meta": "off"}
        )
        payload = fetch_json(f"{BASE_URL}/{endpoint}?{qs}")
        block = payload.get("history", {})
        if not columns:
            columns = block.get("columns", [])
        batch = block.get("data", [])
        if not batch:
            break
        rows.extend(batch)
        cursor = payload.get("history.cursor", {}).get("data", [])
        if cursor:
            idx, total, page_size = cursor[0]
            start = idx + page_size
            if start >= total:
                break
        else:
            if len(batch) < 100:
                break
            start += len(batch)
    return {"columns": columns, "data": rows}


def fetch_security_description(secid: str) -> dict[str, Any]:
    url = f"{BASE_URL}/securities/{urllib.parse.quote(secid)}.json?iss.meta=off&iss.only=description"
    payload = fetch_json(url)
    desc = payload.get("description", {}).get("data", [])
    return {row[0]: row[2] for row in desc if len(row) >= 3}


def candidate_dated_secids(years: range = range(2020, 2028)) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for asset_code, spec in DATED_SERIES.items():
        for year in years:
            y = str(year % 10)
            for m in spec["months"]:
                out.append((asset_code, f"{spec['prefix']}{m}{y}"))
    return out


def fetch_forts_contract(asset_code: str, secid: str) -> dict[str, Any] | None:
    endpoint = f"history/engines/futures/markets/forts/boards/rfud/securities/{secid}.json"
    history = fetch_paginated_history(endpoint, START_DATE, END_DATE)
    if not history["data"]:
        return None
    desc = fetch_security_description(secid)
    # Keep only rows that belong to the expected asset code (prevents ticker collision)
    col_idx = {name: i for i, name in enumerate(history["columns"])}
    ac_idx = col_idx.get("ASSETCODE")
    filtered = [
        r for r in history["data"]
        if ac_idx is None or r[ac_idx] is None or r[ac_idx] == asset_code
    ]
    if not filtered:
        return None
    return {
        "secid": secid,
        "assetCode": asset_code,
        "description": {
            k: desc.get(k)
            for k in ("SECID", "ASSETCODE", "SHORTNAME", "FIRSTTRADE", "LSTTRADE", "LSTDELDATE", "UNIT")
            if k in desc
        },
        "columns": history["columns"],
        "data": filtered,
    }


def fetch_spot_check_date(dt: str) -> dict[str, Any]:
    endpoint = "history/engines/futures/markets/forts/boards/rfud/securities.json"
    columns: list[str] = []
    rows: list[list[Any]] = []
    start = 0
    while True:
        qs = urllib.parse.urlencode({"date": dt, "start": start, "iss.meta": "off"})
        payload = fetch_json(f"{BASE_URL}/{endpoint}?{qs}")
        block = payload.get("history", {})
        if not columns:
            columns = block.get("columns", [])
        batch = block.get("data", [])
        if not batch:
            break
        rows.extend(batch)
        cursor = payload.get("history.cursor", {}).get("data", [])
        if cursor:
            idx, total, page_size = cursor[0]
            start = idx + page_size
            if start >= total:
                break
        else:
            if len(batch) < 100:
                break
            start += len(batch)
    col = {c: i for i, c in enumerate(columns)}
    target_codes = set(DATED_SERIES.keys())
    found: dict[str, list[str]] = {}
    for r in rows:
        ac = r[col["ASSETCODE"]] if "ASSETCODE" in col else None
        sec = r[col["SECID"]] if "SECID" in col else None
        if ac in target_codes and sec and len(sec) <= 5:
            found.setdefault(ac, []).append(sec)
    return {"date": dt, "totalRows": len(rows), "foundOutrights": {k: sorted(v) for k, v in found.items()}}


def write_json_hashed(path: Path, obj: Any) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "startDate": START_DATE,
        "endDate": END_DATE,
        "fetchedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": [],
    }

    # 1. Spot-check dates to verify contract discovery completeness
    print("Checking historical FORTS board snapshots on spot-check dates...")
    spot_checks = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for res in pool.map(fetch_spot_check_date, SPOT_CHECK_DATES):
            spot_checks.append(res)
    manifest["files"].append(write_json_hashed(out_dir / "spot_checks.json", spot_checks))

    # 2. Benchmarks
    print("Fetching benchmarks (RUSFAR, LQDT)...")
    benchmarks_data = {}
    for name, ep in BENCHMARKS.items():
        benchmarks_data[name] = fetch_paginated_history(ep, START_DATE, END_DATE)
        print(f"  {name}: {len(benchmarks_data[name]['data'])} rows")
    manifest["files"].append(write_json_hashed(out_dir / "benchmarks.json", benchmarks_data))

    # 3. Perpetuals
    print("Fetching perpetual futures...")
    perps_data = {}
    for secid in PERPETUALS:
        ep = f"history/engines/futures/markets/forts/boards/rfud/securities/{secid}.json"
        hist = fetch_paginated_history(ep, START_DATE, END_DATE)
        desc = fetch_security_description(secid)
        perps_data[secid] = {
            "secid": secid,
            "description": {
                k: desc.get(k)
                for k in ("SECID", "ASSETCODE", "SHORTNAME", "FIRSTTRADE", "LSTTRADE", "LSTDELDATE", "UNIT")
                if k in desc
            },
            "columns": hist["columns"],
            "data": hist["data"],
        }
        print(f"  {secid}: {len(hist['data'])} rows")
    manifest["files"].append(write_json_hashed(out_dir / "perpetuals.json", perps_data))

    # 4. Dated contracts across all 7 series
    candidates = candidate_dated_secids()
    print(f"Fetching up to {len(candidates)} candidate dated contracts across {len(DATED_SERIES)} series...")
    by_series: dict[str, list[dict[str, Any]]] = {k: [] for k in DATED_SERIES}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(fetch_forts_contract, ac, sec): (ac, sec) for ac, sec in candidates}
        done = 0
        for fut in concurrent.futures.as_completed(futures):
            ac, sec = futures[fut]
            done += 1
            res = fut.result()
            if res is not None:
                by_series[ac].append(res)
            if done % 60 == 0 or done == len(candidates):
                print(f"  progress: {done}/{len(candidates)}")

    for ac, contracts in by_series.items():
        contracts.sort(key=lambda c: (c["description"].get("LSTTRADE") or "9999-99-99", c["secid"]))
        total_rows = sum(len(c["data"]) for c in contracts)
        print(f"  series {ac}: {len(contracts)} contracts, {total_rows} daily rows")
        manifest["files"].append(write_json_hashed(out_dir / f"series_{ac}.json", contracts))

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved manifest to {manifest_path}")


if __name__ == "__main__":
    main()
