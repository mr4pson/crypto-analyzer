"""Evaluate H13 MOEX FORTS data quality, rollover tradability, multiplier consistency, and liquidity.

Strictly a data audit per `docs/research/h13-data-protocol.md`: computes zero
returns, zero strategy P&L, and performs zero parameter selection.
"""

from __future__ import annotations

import bisect
import json
import math
import statistics
import sys
from datetime import date
from pathlib import Path
from typing import Any

from h13_data import DATED_SERIES, END_DATE, PERPETUALS, START_DATE

HOLDOUT_START = "2024-01-01"
ROLL_OFFSET_TRADING_DAYS = 2
MIN_COVERAGE_PCT = 99.0
MIN_ROLLOVER_PCT = 98.0
MIN_MULTIPLIER_COVERAGE_PCT = 99.0
MIN_MULTIPLIER_AGREEMENT_PCT = 95.0
MULTIPLIER_TOLERANCE = 0.02
MIN_MEDIAN_VALUE_RUB = 500_000_000.0
MIN_P10_VALUE_RUB = 100_000_000.0
MIN_QUALIFIED_SERIES = 5
MIN_QUALIFIED_CLASSES = 3


def is_pos_finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0


def is_finite_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p
    lo = math.floor(k)
    hi = math.ceil(k)
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def row_to_dict(columns: list[str], row: list[Any]) -> dict[str, Any]:
    return dict(zip(columns, row))


def is_valid_bar(row: dict[str, Any] | None) -> bool:
    if row is None:
        return False
    o, h, l, c = row.get("OPEN"), row.get("HIGH"), row.get("LOW"), row.get("CLOSE")
    settle = row.get("SETTLEPRICE")
    val, vol = row.get("VALUE"), row.get("VOLUME")
    return (
        is_pos_finite(o)
        and is_pos_finite(h)
        and is_pos_finite(l)
        and is_pos_finite(c)
        and h >= l
        and is_pos_finite(settle)
        and is_pos_finite(val)
        and is_pos_finite(vol)
    )


def implied_multipliers(row: dict[str, Any]) -> tuple[float | None, float | None]:
    op_val = row.get("OPENPOSITIONVALUE")
    op = row.get("OPENPOSITION")
    settle = row.get("SETTLEPRICE")
    m_oi = op_val / (op * settle) if (is_pos_finite(op_val) and is_pos_finite(op) and is_pos_finite(settle)) else None

    val = row.get("VALUE")
    vol = row.get("VOLUME")
    wap = row.get("WAPRICE")
    m_val = val / (vol * wap) if (is_pos_finite(val) and is_pos_finite(vol) and is_pos_finite(wap)) else None
    return m_oi, m_val


def calendar_gaps(dates: list[str], min_gap_days: int = 6) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    for prev, curr in zip(dates, dates[1:]):
        diff = (date.fromisoformat(curr) - date.fromisoformat(prev)).days
        if diff >= min_gap_days:
            gaps.append({"from": prev, "to": curr, "calendarDays": diff})
    return gaps


def contract_roll_index(lsttrade: str | None, calendar: list[str]) -> int | None:
    """Return index in `calendar` where the contract rolls out (2 trading days before LSTTRADE).

    If LSTTRADE is strictly beyond the end of `calendar`, returns `len(calendar)` so the
    contract remains eligible through the end of the audit window.
    """
    if not lsttrade or not calendar:
        return None
    if lsttrade > calendar[-1]:
        return len(calendar)
    exp_idx = bisect.bisect_left(calendar, lsttrade)
    return exp_idx - ROLL_OFFSET_TRADING_DAYS


def build_front_schedule(
    contracts: list[dict[str, Any]],
    calendar: list[str],
) -> tuple[list[dict[str, Any] | None], list[dict[str, Any]]]:
    """Select the front outright contract for each date in `calendar` with rollover 2 days before LSTTRADE.

    Returns `(daily_front, roll_events)` where `daily_front[i]` is the contract dict (or None)
    and `roll_events` lists every scheduled transition from outgoing to incoming contract.
    """
    enriched = []
    for c in contracts:
        lst = c.get("description", {}).get("LSTTRADE")
        if not lst or lst < START_DATE:
            continue
        r_idx = contract_roll_index(lst, calendar)
        if r_idx is None:
            continue
        by_date = {r["TRADEDATE"]: r for r in (row_to_dict(c["columns"], raw) for raw in c["data"])}
        active_dates = sorted(d for d, r in by_date.items() if is_pos_finite(r.get("VOLUME")))
        if not active_dates:
            continue
        enriched.append({
            "secid": c["secid"],
            "lsttrade": lst,
            "roll_idx": r_idx,
            "first_active": active_dates[0],
            "by_date": by_date,
        })
    enriched.sort(key=lambda x: (x["lsttrade"], x["secid"]))

    daily_front: list[dict[str, Any] | None] = []
    roll_events: list[dict[str, Any]] = []
    prev_contract: dict[str, Any] | None = None

    for idx, dt in enumerate(calendar):
        chosen: dict[str, Any] | None = None
        for c in enriched:
            # Eligible if not yet at/past its roll date AND contract already exists on/before dt
            if c["roll_idx"] > idx and c["first_active"] <= dt:
                chosen = c
                break
        daily_front.append(chosen)
        if prev_contract is not None and chosen is not None and chosen["secid"] != prev_contract["secid"]:
            roll_events.append({
                "date": dt,
                "outgoing": prev_contract["secid"],
                "outgoingLsttrade": prev_contract["lsttrade"],
                "incoming": chosen["secid"],
                "incomingLsttrade": chosen["lsttrade"],
                "outgoingValid": is_valid_bar(prev_contract["by_date"].get(dt)),
                "incomingValid": is_valid_bar(chosen["by_date"].get(dt)),
            })
        if chosen is not None:
            prev_contract = chosen

    return daily_front, roll_events


def evaluate_dated_series(
    asset_code: str,
    contracts: list[dict[str, Any]],
    calendar: list[str],
    spot_checks: list[dict[str, Any]],
) -> dict[str, Any]:
    spec = DATED_SERIES[asset_code]
    daily_front, roll_events = build_front_schedule(contracts, calendar)

    # Verify spot-check discovery completeness
    fetched_secids = {c["secid"] for c in contracts}
    missed_from_spot_checks: list[dict[str, Any]] = []
    for snap in spot_checks:
        for sec in snap.get("foundOutrights", {}).get(asset_code, []):
            if sec not in fetched_secids:
                missed_from_spot_checks.append({"date": snap["date"], "secid": sec})

    first_valid_date: str | None = None
    for dt, c in zip(calendar, daily_front):
        if c is not None and is_valid_bar(c["by_date"].get(dt)):
            first_valid_date = dt
            break

    def summarize_window(start_dt: str) -> dict[str, Any]:
        total_days = 0
        valid_days = 0
        zero_vol_days = 0
        missing_ohlc_days = 0
        mult_recoverable = 0
        mult_both = 0
        mult_agreed = 0
        max_mult_diff = 0.0
        values_rub: list[float] = []
        numtrades_list: list[float] = []
        oi_values_rub: list[float] = []

        for dt, c in zip(calendar, daily_front):
            if dt < start_dt:
                continue
            total_days += 1
            row = c["by_date"].get(dt) if c is not None else None
            if is_valid_bar(row):
                valid_days += 1
                assert row is not None
                values_rub.append(float(row["VALUE"]))
                if is_finite_num(row.get("NUMTRADES")):
                    numtrades_list.append(float(row["NUMTRADES"]))
                if is_pos_finite(row.get("OPENPOSITIONVALUE")):
                    oi_values_rub.append(float(row["OPENPOSITIONVALUE"]))
                m_oi, m_val = implied_multipliers(row)
                if m_oi is not None or m_val is not None:
                    mult_recoverable += 1
                if m_oi is not None and m_val is not None:
                    mult_both += 1
                    diff = abs(m_val - m_oi) / m_oi
                    if diff > max_mult_diff:
                        max_mult_diff = diff
                    if diff <= MULTIPLIER_TOLERANCE:
                        mult_agreed += 1
            else:
                if row is None or not is_pos_finite(row.get("VOLUME")):
                    zero_vol_days += 1
                else:
                    missing_ohlc_days += 1

        rolls = [e for e in roll_events if e["date"] >= start_dt]
        valid_rolls = sum(1 for e in rolls if e["outgoingValid"] and e["incomingValid"])
        failed_rolls = [e for e in rolls if not (e["outgoingValid"] and e["incomingValid"])]

        cov_pct = (valid_days / total_days * 100.0) if total_days else 0.0
        roll_pct = (valid_rolls / len(rolls) * 100.0) if rolls else 100.0
        mult_cov_pct = (mult_recoverable / total_days * 100.0) if total_days else 0.0
        mult_agree_pct = (mult_agreed / mult_both * 100.0) if mult_both else 0.0

        return {
            "totalDays": total_days,
            "validDays": valid_days,
            "coveragePct": round(cov_pct, 4),
            "zeroVolumeOrMissingDays": zero_vol_days,
            "missingOhlcWithVolumeDays": missing_ohlc_days,
            "rolloverCount": len(rolls),
            "rolloverValidCount": valid_rolls,
            "rolloverValidPct": round(roll_pct, 4),
            "failedRollovers": failed_rolls,
            "multiplierRecoverablePct": round(mult_cov_pct, 4),
            "multiplierComparedDays": mult_both,
            "multiplierAgreementPct": round(mult_agree_pct, 4),
            "maxMultiplierRelativeDiff": round(max_mult_diff, 6),
            "medianValueRub": round(statistics.median(values_rub), 2) if values_rub else None,
            "p10ValueRub": round(percentile(values_rub, 0.10), 2) if values_rub else None,
            "medianNumTrades": round(statistics.median(numtrades_list), 1) if numtrades_list else None,
            "medianOpenPositionValueRub": round(statistics.median(oi_values_rub), 2) if oi_values_rub else None,
        }

    full_stats = summarize_window(START_DATE)
    holdout_stats = summarize_window(HOLDOUT_START)

    checks = {
        "coverageGe99": holdout_stats["coveragePct"] >= MIN_COVERAGE_PCT,
        "rolloverGe98": holdout_stats["rolloverValidPct"] >= MIN_ROLLOVER_PCT,
        "multiplierRecoverableGe99": holdout_stats["multiplierRecoverablePct"] >= MIN_MULTIPLIER_COVERAGE_PCT,
        "multiplierAgreementGe95": holdout_stats["multiplierAgreementPct"] >= MIN_MULTIPLIER_AGREEMENT_PCT,
        "medianValueGe500m": (holdout_stats["medianValueRub"] or 0.0) >= MIN_MEDIAN_VALUE_RUB,
        "p10ValueGe100m": (holdout_stats["p10ValueRub"] or 0.0) >= MIN_P10_VALUE_RUB,
    }
    passed = all(checks.values())

    return {
        "assetCode": asset_code,
        "assetClass": spec["asset_class"],
        "quoteCurrency": spec["quote_ccy"],
        "contractsFetched": len(contracts),
        "firstValidDate": first_valid_date,
        "missedInSpotChecks": missed_from_spot_checks,
        "full": full_stats,
        "holdout": holdout_stats,
        "checks": checks,
        "passed": passed,
    }


def evaluate_perpetual(secid: str, payload: dict[str, Any], calendar: list[str]) -> dict[str, Any]:
    by_date = {r["TRADEDATE"]: r for r in (row_to_dict(payload["columns"], raw) for raw in payload["data"])}
    active_dates = sorted(d for d, r in by_date.items() if is_valid_bar(r))
    first_date = active_dates[0] if active_dates else None

    holdout_dates = [d for d in calendar if d >= HOLDOUT_START]
    valid_days = 0
    swaprate_present = 0
    swaprate_nonzero = 0
    swaprate_currs: set[str] = set()
    values_rub: list[float] = []
    numtrades: list[float] = []
    oi_vals: list[float] = []

    for dt in holdout_dates:
        row = by_date.get(dt)
        if is_valid_bar(row):
            valid_days += 1
            assert row is not None
            values_rub.append(float(row["VALUE"]))
            if is_finite_num(row.get("NUMTRADES")):
                numtrades.append(float(row["NUMTRADES"]))
            if is_pos_finite(row.get("OPENPOSITIONVALUE")):
                oi_vals.append(float(row["OPENPOSITIONVALUE"]))
        if row is not None and is_finite_num(row.get("SWAPRATE")):
            swaprate_present += 1
            if float(row["SWAPRATE"]) != 0.0:
                swaprate_nonzero += 1
            if row.get("SWAPRATE_CURR"):
                swaprate_currs.add(str(row["SWAPRATE_CURR"]))

    n = len(holdout_dates)
    cov_pct = (valid_days / n * 100.0) if n else 0.0
    swap_pct = (swaprate_present / n * 100.0) if n else 0.0
    med_val = round(statistics.median(values_rub), 2) if values_rub else None
    p10_val = round(percentile(values_rub, 0.10), 2) if values_rub else None

    checks = {
        "coverageGe99": cov_pct >= MIN_COVERAGE_PCT,
        "swaprateGe99": swap_pct >= MIN_COVERAGE_PCT,
        "medianValueGe500m": (med_val or 0.0) >= MIN_MEDIAN_VALUE_RUB,
        "p10ValueGe100m": (p10_val or 0.0) >= MIN_P10_VALUE_RUB,
    }
    return {
        "secid": secid,
        "unit": payload.get("description", {}).get("UNIT"),
        "firstValidDate": first_date,
        "totalRowsFetched": len(payload["data"]),
        "holdout": {
            "totalDays": n,
            "validDays": valid_days,
            "coveragePct": round(cov_pct, 4),
            "swapratePresentDays": swaprate_present,
            "swapratePresentPct": round(swap_pct, 4),
            "swaprateNonZeroDays": swaprate_nonzero,
            "swaprateCurrencies": sorted(swaprate_currs),
            "medianValueRub": med_val,
            "p10ValueRub": p10_val,
            "medianNumTrades": round(statistics.median(numtrades), 1) if numtrades else None,
            "medianOpenPositionValueRub": round(statistics.median(oi_vals), 2) if oi_vals else None,
        },
        "checks": checks,
        "passed": all(checks.values()),
    }


def evaluate_benchmarks(benchmarks: dict[str, Any], forts_calendar: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, payload in benchmarks.items():
        cols = payload["columns"]
        by_date = {r["TRADEDATE"]: r for r in (row_to_dict(cols, raw) for raw in payload["data"])}
        dates = sorted(by_date.keys())
        val_field = "CLOSE"
        valid_full = 0
        invalid_full = 0
        valid_holdout = 0
        holdout_days = [d for d in forts_calendar if d >= HOLDOUT_START]
        for dt in forts_calendar:
            row = by_date.get(dt)
            v = row.get(val_field) if row else None
            if is_finite_num(v) and float(v) >= 0:
                valid_full += 1
                if dt >= HOLDOUT_START:
                    valid_holdout += 1
            elif row is not None:
                invalid_full += 1

        full_pct = (valid_full / len(forts_calendar) * 100.0) if forts_calendar else 0.0
        holdout_pct = (valid_holdout / len(holdout_days) * 100.0) if holdout_days else 0.0
        out[name] = {
            "firstDate": dates[0] if dates else None,
            "lastDate": dates[-1] if dates else None,
            "totalRows": len(dates),
            "fullCoveragePct": round(full_pct, 4),
            "holdoutCoveragePct": round(holdout_pct, 4),
            "invalidValueDays": invalid_full,
            "passed": full_pct >= MIN_COVERAGE_PCT and holdout_pct >= MIN_COVERAGE_PCT and invalid_full == 0,
        }
    return out


def build_forts_calendar(series_data: dict[str, list[dict[str, Any]]], perps_data: dict[str, Any]) -> list[str]:
    dates: set[str] = set()
    for contracts in series_data.values():
        for c in contracts:
            col = {k: i for i, k in enumerate(c["columns"])}
            dt_i, vol_i = col["TRADEDATE"], col["VOLUME"]
            for raw in c["data"]:
                if is_pos_finite(raw[vol_i]):
                    dates.add(raw[dt_i])
    for p in perps_data.values():
        col = {k: i for i, k in enumerate(p["columns"])}
        dt_i, vol_i = col["TRADEDATE"], col["VOLUME"]
        for raw in p["data"]:
            if is_pos_finite(raw[vol_i]):
                dates.add(raw[dt_i])
    return sorted(d for d in dates if START_DATE <= d <= END_DATE)


def run_audit(data_dir: Path) -> dict[str, Any]:
    manifest = json.loads((data_dir / "manifest.json").read_text(encoding="utf-8"))
    spot_checks = json.loads((data_dir / "spot_checks.json").read_text(encoding="utf-8"))
    benchmarks = json.loads((data_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps = json.loads((data_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((data_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in DATED_SERIES
    }

    forts_calendar = build_forts_calendar(series_data, perps)
    holdout_calendar = [d for d in forts_calendar if d >= HOLDOUT_START]
    gaps = calendar_gaps(forts_calendar)

    bench_results = evaluate_benchmarks(benchmarks, forts_calendar)
    dated_results = {
        ac: evaluate_dated_series(ac, series_data[ac], forts_calendar, spot_checks)
        for ac in DATED_SERIES
    }
    perp_results = {
        secid: evaluate_perpetual(secid, perps[secid], forts_calendar)
        for secid in PERPETUALS
    }

    passed_series = [ac for ac, r in dated_results.items() if r["passed"]]
    passed_classes = sorted({dated_results[ac]["assetClass"] for ac in passed_series})
    passed_perps = [s for s, r in perp_results.items() if r["passed"]]

    overall_passed = (
        bench_results["RUSFAR"]["passed"]
        and len(passed_series) >= MIN_QUALIFIED_SERIES
        and len(passed_classes) >= MIN_QUALIFIED_CLASSES
    )

    return {
        "protocol": "docs/research/h13-data-protocol.md",
        "range": {"start": START_DATE, "holdoutStart": HOLDOUT_START, "end": END_DATE},
        "manifest": manifest,
        "calendar": {
            "fortsTradingDaysFull": len(forts_calendar),
            "fortsTradingDaysHoldout": len(holdout_calendar),
            "firstDate": forts_calendar[0] if forts_calendar else None,
            "lastDate": forts_calendar[-1] if forts_calendar else None,
            "gapsGe6CalendarDays": gaps,
        },
        "benchmarks": bench_results,
        "datedSeries": dated_results,
        "perpetuals": perp_results,
        "summary": {
            "rusfarPassed": bench_results["RUSFAR"]["passed"],
            "passedDatedSeries": passed_series,
            "passedDatedClasses": passed_classes,
            "passedPerpetuals": passed_perps,
            "overallGatePassed": overall_passed,
        },
    }


def main() -> None:
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h13-data-results.json")
    results = run_audit(data_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    s = results["summary"]
    print(f"H13 audit written to {out_path}")
    print(
        f"RUSFAR={s['rusfarPassed']} | dated passed={len(s['passedDatedSeries'])}/7 ({s['passedDatedSeries']}) "
        f"| classes={s['passedDatedClasses']} | perps passed={s['passedPerpetuals']} | OVERALL={s['overallGatePassed']}"
    )


if __name__ == "__main__":
    main()
