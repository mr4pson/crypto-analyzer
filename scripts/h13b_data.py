"""Fetch raw MOEX ISS daily history (2013-06-01..2019-12-31) and 2024-2026 10-min
execution candles for the H13b experiment.

Per `docs/research/h13b-protocol.md`, no returns or strategy P&L are computed here.
Raw JSON snapshots are cached under `tmp/h13b/` with SHA-256 hashes in `tmp/h13b/manifest.json`.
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

from h13 import (
    HOLDOUT_START,
    build_forts_calendar,
    build_front_schedule,
    is_pos_finite,
    row_to_dict,
)
from h13_data import DATED_SERIES as H13_DATED_SERIES
from h13a import is_new_week

WARMUP_START_DATE = "2013-06-01"
EVAL_START_DATE = "2014-01-06"
END_DATE = "2019-12-31"
BASE_URL = "https://iss.moex.com/iss"

MONTH_CODES = ["F", "G", "H", "J", "K", "M", "N", "Q", "U", "V", "X", "Z"]
QUARTER_CODES = ["H", "M", "U", "Z"]

H13B_SERIES: dict[str, dict[str, Any]] = {
    "BR": {"prefix": "BR", "months": MONTH_CODES, "asset_class": "energy", "quote_ccy": "USD"},
    "GOLD": {"prefix": "GD", "months": QUARTER_CODES, "asset_class": "metals", "quote_ccy": "USD"},
    "SILV": {"prefix": "SV", "months": QUARTER_CODES, "asset_class": "metals", "quote_ccy": "USD"},
    "Si": {"prefix": "Si", "months": QUARTER_CODES, "asset_class": "fx", "quote_ccy": "RUB"},
    "MIX": {"prefix": "MX", "months": QUARTER_CODES, "asset_class": "equity_index", "quote_ccy": "RUB"},
}

SPOT_CHECK_DATES = [
    "2014-04-15",
    "2015-04-15",
    "2016-04-15",
    "2017-04-17",
    "2018-04-16",
    "2019-04-15",
]


def fetch_json(url: str, retries: int = 5) -> dict[str, Any]:
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": "crypto-analyzer-h13b/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as err:
            last_err = err
            time.sleep(0.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}")


def fetch_paginated_history(endpoint: str, start_date: str, end_date: str) -> dict[str, Any]:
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


def candidate_contracts_2013_2020() -> list[tuple[str, str, int]]:
    """Generate `(asset_code, base_secid, year)` tuples across 2013..2020.

    MOEX ISS stores expired <=2018 contracts under `{base}_{year}`, except some
    pre-2018 rows (notably `Si*8` in 2017 and `BRF8`) remain under plain `{base}`.
    We fetch and merge both safely bounded to `[year-2, year]` to prevent any
    10-year ticker collision.
    """
    out: list[tuple[str, str, int]] = []
    for asset_code, spec in H13B_SERIES.items():
        prefix = spec["prefix"]
        for year in range(2013, 2021):
            y = str(year % 10)
            for m in spec["months"]:
                out.append((asset_code, f"{prefix}{m}{y}", year))
    return out


def row_matches_asset(row: dict[str, Any], asset_code: str) -> bool:
    ac = row.get("ASSETCODE")
    sn = row.get("SHORTNAME") or ""
    if ac:
        return ac == asset_code
    return sn.startswith(f"{asset_code}-")


def fetch_forts_contract_hist(asset_code: str, base_secid: str, year: int) -> dict[str, Any] | None:
    # Restrict fetch window tightly around `year` so a 4-char ticker cannot collide +/- 10 years
    win_start = max(WARMUP_START_DATE, f"{year - 2}-01-01")
    win_end = min(END_DATE, f"{year}-12-31")
    if win_start > win_end:
        return None

    suffixed_secid = f"{base_secid}_{year}" if year <= 2018 else base_secid
    ep_primary = f"history/engines/futures/markets/forts/boards/rfud/securities/{suffixed_secid}.json"
    hist_primary = fetch_paginated_history(ep_primary, win_start, win_end)

    hist_plain: dict[str, Any] = {"columns": [], "data": []}
    if year <= 2018:
        ep_plain = f"history/engines/futures/markets/forts/boards/rfud/securities/{base_secid}.json"
        hist_plain = fetch_paginated_history(ep_plain, win_start, win_end)

    if not hist_primary["data"] and not hist_plain["data"]:
        return None

    cols = hist_primary["columns"] or hist_plain["columns"]
    merged_by_date: dict[str, list[Any]] = {}
    # Load plain first, then let suffixed overwrite any overlapping date
    for block in (hist_plain, hist_primary):
        b_cols = block["columns"]
        for raw in block["data"]:
            rd = row_to_dict(b_cols, raw)
            dt = rd.get("TRADEDATE")
            if not dt or not row_matches_asset(rd, asset_code):
                continue
            # Align column order if needed
            if b_cols == cols:
                merged_by_date[str(dt)] = raw
            else:
                merged_by_date[str(dt)] = [rd.get(c) for c in cols]

    if not merged_by_date:
        return None

    sorted_dates = sorted(merged_by_date.keys())
    filtered = [merged_by_date[d] for d in sorted_dates]
    active_dates = [
        d for d in sorted_dates
        if is_pos_finite(row_to_dict(cols, merged_by_date[d]).get("VOLUME"))
    ]
    if not active_dates:
        return None

    canonical_secid = suffixed_secid if hist_primary["data"] else base_secid
    desc = fetch_security_description(canonical_secid)
    desc_lst = desc.get("LSTTRADE")
    # Guard against 10-year future LSTTRADE metadata on plain 4-char tickers (e.g. SiH8 -> 2028)
    if desc_lst and f"{year - 1}-01-01" <= str(desc_lst) <= f"{year + 1}-01-31":
        eff_lst = str(desc_lst)
        lst_source = "description"
    else:
        eff_lst = active_dates[-1]
        lst_source = "last_active_date"

    return {
        "secid": canonical_secid,
        "mergedPlain": bool(year <= 2018 and hist_plain["data"] and hist_primary["data"]),
        "assetCode": asset_code,
        "description": {
            k: desc.get(k)
            for k in ("SECID", "ASSETCODE", "SHORTNAME", "FIRSTTRADE", "LSTTRADE", "LSTDELDATE", "UNIT")
            if k in desc
        },
        "effectiveLsttrade": eff_lst,
        "lsttradeSource": lst_source,
        "columns": cols,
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

    found: dict[str, list[str]] = {}
    for raw in rows:
        rd = row_to_dict(columns, raw)
        sec = rd.get("SECID") or ""
        sn = rd.get("SHORTNAME") or ""
        ac = rd.get("ASSETCODE") or ""
        # Identify outright contracts (shortnames like 'BR-5.14', 'Si-6.14', etc.)
        for target_ac in H13B_SERIES:
            if (ac == target_ac or sn.startswith(f"{target_ac}-")) and is_pos_finite(rd.get("VOLUME")):
                # Exclude calendar spreads (contain two months or space)
                if " " not in sn and "-" in sn:
                    found.setdefault(target_ac, []).append(sec)
                    break
    return {"date": dt, "totalRows": len(rows), "foundOutrights": {k: sorted(set(v)) for k, v in found.items()}}


def extract_1010_execution(candles_cols: list[str], candles_data: list[list[Any]]) -> dict[str, Any]:
    """Extract main-session 10:10 MSK execution price from 10-minute MOEX ISS candles.

    Priority per preregistered protocol:
    1. `open` of the `10:10:00` bar (first trade after 10:00-10:09:59 main-session opening auction).
    2. `close` of the `10:00:00` bar (if 10:10 bar is absent).
    3. `open` of the earliest bar with timestamp >= `10:00:00`.
    """
    if not candles_data or not candles_cols:
        return {"execPrice": None, "source": "missing", "barCount": 0}

    bars = [row_to_dict(candles_cols, r) for r in candles_data]
    first_bar = bars[0]
    bar_1000 = None
    bar_1010 = None
    first_after_1000 = None
    for b in bars:
        tm = str(b.get("begin", ""))[11:19]
        if tm == "10:00:00":
            bar_1000 = b
        elif tm == "10:10:00":
            bar_1010 = b
        if tm >= "10:00:00" and first_after_1000 is None:
            first_after_1000 = b

    exec_price = None
    source = "missing"
    if bar_1010 is not None and is_pos_finite(bar_1010.get("open")):
        exec_price = float(bar_1010["open"])
        source = "10:10_open"
    elif bar_1000 is not None and is_pos_finite(bar_1000.get("close")):
        exec_price = float(bar_1000["close"])
        source = "10:00_close"
    elif first_after_1000 is not None and is_pos_finite(first_after_1000.get("open")):
        exec_price = float(first_after_1000["open"])
        source = f"first_ge_10:00_{str(first_after_1000.get('begin', ''))[11:19]}"

    return {
        "execPrice": exec_price,
        "source": source,
        "barCount": len(bars),
        "firstBarBegin": first_bar.get("begin"),
        "firstBarOpen": first_bar.get("open"),
        "firstBarVol": first_bar.get("volume"),
        "bar1000Open": bar_1000.get("open") if bar_1000 else None,
        "bar1000Close": bar_1000.get("close") if bar_1000 else None,
        "bar1000Vol": bar_1000.get("volume") if bar_1000 else None,
        "bar1010Open": bar_1010.get("open") if bar_1010 else None,
        "bar1010Vol": bar_1010.get("volume") if bar_1010 else None,
    }


def collect_2024_2026_execution_pairs(h13_dir: Path) -> list[tuple[str, str]]:
    """Determine every `(secid, date)` pair traded on 2024-2026 weekly rebalances and rollovers."""
    perps = json.loads((h13_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13_DATED_SERIES
    }
    calendar = build_forts_calendar(series_data, perps)
    holdout_idx = next(i for i, d in enumerate(calendar) if d >= HOLDOUT_START)

    pairs: set[tuple[str, str]] = set()
    for ac in H13_DATED_SERIES:
        front, roll_events = build_front_schedule(series_data[ac], calendar)
        # Rebalance dates in 2024-2026
        for t in range(holdout_idx, len(calendar)):
            if is_new_week(calendar, t, holdout_idx):
                c = front[t]
                if c is not None:
                    pairs.add((c["secid"], calendar[t]))
        # Rollover dates in 2024-2026 (both outgoing and incoming contracts)
        for ev in roll_events:
            if ev["date"] >= HOLDOUT_START:
                pairs.add((ev["outgoing"], ev["date"]))
                pairs.add((ev["incoming"], ev["date"]))
    return sorted(pairs)


def fetch_10m_pair(pair: tuple[str, str]) -> tuple[str, str, dict[str, Any]]:
    secid, dt = pair
    qs = urllib.parse.urlencode({"from": dt, "till": dt, "interval": 10, "iss.meta": "off"})
    url = f"{BASE_URL}/engines/futures/markets/forts/boards/rfud/securities/{urllib.parse.quote(secid)}/candles.json?{qs}"
    payload = fetch_json(url)
    block = payload.get("candles", {})
    summary = extract_1010_execution(block.get("columns", []), block.get("data", []))
    return secid, dt, summary


def write_json_hashed(path: Path, obj: Any) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return {"file": path.name, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def main() -> None:
    out_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13b")
    h13_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tmp/h13")
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "warmupStartDate": WARMUP_START_DATE,
        "evalStartDate": EVAL_START_DATE,
        "endDate": END_DATE,
        "fetchedAtUtc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "files": [],
    }

    # 1. Spot-check dates (2014..2019)
    print("Fetching 2014-2019 FORTS board spot checks...")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        spot_checks = list(pool.map(fetch_spot_check_date, SPOT_CHECK_DATES))
    manifest["files"].append(write_json_hashed(out_dir / "spot_checks.json", spot_checks))

    # 2. Benchmarks (MOEXREPO 2013-2019 + RUSFAR 2018-2019 overlap)
    print("Fetching MOEXREPO (2013-2019) and RUSFAR (2018-2019 overlap)...")
    benchmarks = {
        "MOEXREPO": fetch_paginated_history(
            "history/engines/stock/markets/index/securities/MOEXREPO.json",
            WARMUP_START_DATE,
            END_DATE,
        ),
        "RUSFAR_OVERLAP": fetch_paginated_history(
            "history/engines/stock/markets/index/securities/RUSFAR.json",
            "2018-01-01",
            END_DATE,
        ),
    }
    print(f"  MOEXREPO: {len(benchmarks['MOEXREPO']['data'])} rows")
    print(f"  RUSFAR_OVERLAP: {len(benchmarks['RUSFAR_OVERLAP']['data'])} rows")
    manifest["files"].append(write_json_hashed(out_dir / "benchmarks.json", benchmarks))

    # 3. Dated contracts across 5 series (2013-06-01..2019-12-31)
    candidates = candidate_contracts_2013_2020()
    print(f"Fetching up to {len(candidates)} candidate contracts across {len(H13B_SERIES)} series...")
    by_series: dict[str, list[dict[str, Any]]] = {k: [] for k in H13B_SERIES}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {
            pool.submit(fetch_forts_contract_hist, ac, base_sec, yr): (ac, base_sec, yr)
            for ac, base_sec, yr in candidates
        }
        done = 0
        for fut in concurrent.futures.as_completed(futs):
            ac, _, _ = futs[fut]
            done += 1
            res = fut.result()
            if res is not None:
                by_series[ac].append(res)
            if done % 50 == 0 or done == len(candidates):
                print(f"  progress: {done}/{len(candidates)}")

    for ac, contracts in by_series.items():
        contracts.sort(key=lambda c: (c.get("effectiveLsttrade") or "9999-99-99", c["secid"]))
        total_rows = sum(len(c["data"]) for c in contracts)
        fallbacks = sum(1 for c in contracts if c.get("lsttradeSource") != "description")
        merged_n = sum(1 for c in contracts if c.get("mergedPlain"))
        print(
            f"  series {ac}: {len(contracts)} contracts, {total_rows} rows "
            f"(lsttrade fallback: {fallbacks}, merged plain+suffixed: {merged_n})"
        )
        manifest["files"].append(write_json_hashed(out_dir / f"series_{ac}.json", contracts))

    # 4. 2024-2026 10-minute execution bars for main-session 10:10 MSK audit (reuse cache if present)
    intraday_path = out_dir / "intraday_2024_2026_10m.json"
    if intraday_path.exists():
        raw_bytes = intraday_path.read_bytes()
        print(f"Reusing existing {intraday_path.name} ({len(raw_bytes)} bytes)")
        manifest["files"].append({
            "file": intraday_path.name,
            "bytes": len(raw_bytes),
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        })
    elif (h13_dir / "perpetuals.json").exists():
        pairs = collect_2024_2026_execution_pairs(h13_dir)
        print(f"Fetching 10-min execution candles for {len(pairs)} (secid, date) pairs in 2024-2026...")
        intraday_map: dict[str, dict[str, Any]] = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            futs = [pool.submit(fetch_10m_pair, p) for p in pairs]
            done = 0
            for fut in concurrent.futures.as_completed(futs):
                secid, dt, summary = fut.result()
                intraday_map[f"{secid}|{dt}"] = summary
                done += 1
                if done % 200 == 0 or done == len(pairs):
                    print(f"  10m progress: {done}/{len(pairs)}")
        ok_count = sum(1 for v in intraday_map.values() if v.get("execPrice") is not None)
        print(f"  10m execution prices resolved: {ok_count}/{len(pairs)}")
        manifest["files"].append(write_json_hashed(out_dir / "intraday_2024_2026_10m.json", intraday_map))
    else:
        print(f"Warning: {h13_dir} not found; skipping 2024-2026 10-min candles.")

    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Saved manifest to {manifest_path}")


if __name__ == "__main__":
    main()
