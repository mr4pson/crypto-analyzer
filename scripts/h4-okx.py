"""Audit OKX history and screen a fixed-quantity spot/perp carry trade."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
from statistics import median

HOUR = 3_600_000
DAY = 24 * HOUR
MARK_STEP = 4 * HOUR
STANDARD_FUNDING = 8 * HOUR
SETTLEMENT_CLOCK_TOLERANCE = 3_000
UTC = timezone.utc


def millis(day):
    return int(datetime.combine(day, datetime.min.time(), UTC).timestamp() * 1000)


def stamp(ts):
    return datetime.fromtimestamp(ts / 1000, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def month_starts(start, end):
    cursor = start.replace(day=1)
    while cursor <= end:
        yield cursor
        cursor = (cursor + timedelta(days=32)).replace(day=1)


def prices(data, end, step):
    rows = {int(ts): bar for ts, bar in data.items() if int(ts) <= end}
    if not rows or any(ts % step for ts in rows):
        raise ValueError("empty or unaligned price series")
    return rows


def coverage(rows, step):
    times = sorted(rows)
    gaps = [(stamp(before + step), stamp(after - step), (after - before) // step - 1)
            for before, after in zip(times, times[1:]) if after - before > step]
    return {"first": stamp(times[0]), "last": stamp(times[-1]), "rows": len(times),
            "missing": sum(count for _, _, count in gaps), "gaps": gaps}


def funding_data(archive, recent, end):
    archive = {int(ts): rate for ts, rate in archive.items() if int(ts) < end}
    recent = {int(ts): rates for ts, rates in recent.items() if int(ts) < end}
    actual = {ts: rates[0] for ts, rates in recent.items() if rates[0] is not None}
    overlap = archive.keys() & actual.keys()
    mismatch = {ts: archive[ts] - actual[ts] for ts in overlap if abs(archive[ts] - actual[ts]) > 1e-12}
    # A recent record with no realized rate remains unknown, even if an archive estimate is present.
    raw = {ts: rate for ts, rate in archive.items() if ts not in recent} | actual
    merged = {}
    aligned = 0
    for ts, rate in raw.items():
        slot = round(ts / STANDARD_FUNDING) * STANDARD_FUNDING
        if 0 < abs(ts - slot) <= SETTLEMENT_CLOCK_TOLERANCE:
            ts = slot
            aligned += 1
        if ts >= end:
            continue
        if ts in merged:
            raise ValueError(f"funding timestamps collide after slot alignment: {stamp(ts)}")
        merged[ts] = rate
    times = sorted(merged)
    if not times:
        raise ValueError("no usable funding")
    intervals = Counter(after - before for before, after in zip(times, times[1:]))
    missing = [(stamp(before), stamp(after), (after - before) / HOUR)
               for before, after in zip(times, times[1:]) if after - before > STANDARD_FUNDING]
    report = {
        "archiveFirst": stamp(min(archive)), "archiveLast": stamp(max(archive)), "archiveRows": len(archive),
        "restFirst": stamp(min(recent)) if recent else None,
        "restLast": stamp(max(recent)) if recent else None, "restRows": len(recent),
        "restNullActual": sorted(stamp(ts) for ts in recent if ts not in actual),
        "compared": len(overlap), "differentFromRealized": len(mismatch),
        "maxAbsoluteDifference": max(map(abs, mismatch.values()), default=0),
        "alignedWithin3Seconds": aligned,
        "nominalSlotsMissing": sum(ts not in merged for ts in range(
            -(-times[0] // STANDARD_FUNDING) * STANDARD_FUNDING, end, STANDARD_FUNDING)),
        "combinedFirst": stamp(times[0]), "combinedLast": stamp(times[-1]), "combinedRows": len(times),
        "intervalHours": {ms / HOUR: count for ms, count in sorted(intervals.items())},
        "gapsOver8h": missing,
    }
    return merged, report


def round_trip(spot_open, perp_open, spot_exit, perp_exit, funding, cost_scale):
    slip = 0.0005 * cost_scale
    spot_fee = 0.001 * cost_scale
    perp_fee = 0.0005 * cost_scale
    buy_spot, sell_spot = spot_open * (1 + slip), spot_exit * (1 - slip)
    sell_perp, buy_perp = perp_open * (1 - slip), perp_exit * (1 + slip)
    fees = (buy_spot + sell_spot) * spot_fee + (sell_perp + buy_perp) * perp_fee
    basis = (spot_exit - spot_open) + (perp_open - perp_exit)
    slippage = slip * (spot_open + spot_exit + perp_open + perp_exit)
    capital = buy_spot * (1 + spot_fee) + perp_open
    return {"funding": funding / capital, "basis": basis / capital, "fees": fees / capital,
            "slippage": slippage / capital, "net": (funding + basis - fees - slippage) / capital}


def carry_window(start, end, spot, perp, mark, rates):
    if any(ts not in spot or ts not in perp for ts in range(start, end + 1, DAY)):
        return {"unavailable": "spot/perp day gap"}
    if any(ts not in mark for ts in range(start, end, MARK_STEP)):
        return {"unavailable": "4h mark gap"}
    settlements = sorted((ts, rate) for ts, rate in rates.items() if start < ts < end)
    bounds = [start, *(ts for ts, _ in settlements), end]
    if any(b - a > STANDARD_FUNDING for a, b in zip(bounds, bounds[1:])):
        return {"unavailable": "funding gap"}
    if any(ts % MARK_STEP or ts - MARK_STEP not in mark for ts, _ in settlements):
        return {"unavailable": "no 4h mark close at settlement"}
    cashflows = {ts: mark[ts - MARK_STEP][3] * rate for ts, rate in settlements}
    spot_open, perp_open, spot_exit, perp_exit = (spot[start][0], perp[start][0], spot[end][0], perp[end][0])
    funding = math.fsum(cashflows.values())
    result = {}
    for name, scale in (("normal", 1), ("stress", 2)):
        accrued = 0.0
        buffer = math.inf
        start_perp_fill = perp_open * (1 - 0.0005 * scale)
        initial_margin = perp_open - start_perp_fill * 0.0005 * scale
        for ts in range(start, end, MARK_STEP):
            accrued += cashflows.get(ts, 0)
            high = mark[ts][1]
            residual = initial_margin + start_perp_fill - high + accrued - 0.01 * high
            buffer = min(buffer, residual / perp_open)
        result[name] = round_trip(spot_open, perp_open, spot_exit, perp_exit, funding, scale)
        result[name]["minMarginBuffer"] = buffer
    return {"settlements": len(settlements), **result}


def summarize(windows, key, chain=True):
    valued = [row[key] for row in windows if "unavailable" not in row]
    if not valued:
        return {"windows": len(windows), "priced": 0}
    compounding_valid = len(valued) == len(windows) and all(row["minMarginBuffer"] > 0 for row in valued)
    return {
        "windows": len(windows), "priced": len(valued),
        "medianNet": median(row["net"] for row in valued),
        "medianFunding": median(row["funding"] for row in valued),
        "medianBasis": median(row["basis"] for row in valued),
        "medianTradingCost": median(row["fees"] + row["slippage"] for row in valued),
        "positive": sum(row["net"] > 0 for row in valued),
        "marginFlags": sum(row["minMarginBuffer"] <= 0 for row in valued),
        "worstNet": min(row["net"] for row in valued),
        "compound": math.prod(1 + row["net"] for row in valued) - 1 if chain and compounding_valid else None,
    }


def assess(market, end_day):
    end = millis(end_day)
    spot, perp = (prices(market[kind], end, DAY) for kind in ("spot", "perp"))
    mark = prices(market["mark"], end - MARK_STEP, MARK_STEP)
    rates, funding = funding_data(market["archiveRates"], market["recent"], end)
    funding["archiveFiles"] = len(market["archives"])
    funding["missingArchiveMonths"] = [
        str(month) for month in month_starts(date.fromisoformat(min(market["archives"])), end_day - timedelta(days=1))
        if str(month) not in market["archives"]
    ]
    funding["withoutMarkMatch"] = [
        stamp(ts) for ts in sorted(rates) if ts % MARK_STEP or ts - MARK_STEP not in mark
    ]
    overlap = set(spot) & perp.keys()
    daily_basis = {ts: perp[ts][0] / spot[ts][0] - 1 for ts in sorted(overlap)}
    basis = coverage(daily_basis, DAY) | {
        "median": median(daily_basis.values()), "negative": sum(value < 0 for value in daily_basis.values()),
        "min": min(daily_basis.values()), "max": max(daily_basis.values()),
    }
    first = datetime.fromtimestamp(max(min(rates), min(overlap), min(mark)) / 1000, UTC).date()
    bounds = [month for month in month_starts(first, end_day) if month >= first]
    monthly = [
        {"start": str(a), "end": str(b), **carry_window(millis(a), millis(b), spot, perp, mark, rates)}
        for a, b in zip(bounds, bounds[1:])
    ]
    grouped = {"all": monthly, "latest12": monthly[-12:]}
    for year in sorted({date.fromisoformat(row["start"]).year for row in monthly}):
        grouped[str(year)] = [row for row in monthly if row["start"].startswith(str(year))]
    start90 = end_day - timedelta(days=90)
    start365 = end_day - timedelta(days=365)
    rolling = {}
    for horizon in (90, 365):
        horizon_delta = timedelta(days=horizon)
        rows = [
            {"start": str(bound - horizon_delta), "end": str(bound),
             **carry_window(millis(bound - horizon_delta), millis(bound), spot, perp, mark, rates)}
            for bound in bounds if bound - horizon_delta >= first
        ]
        rolling[str(horizon)] = {"windows": rows, "summary": {
            mode: summarize(rows, mode, chain=False) for mode in ("normal", "stress")
        }}
    return {
        "instrument": market["instrument"],
        "coverage": {"spot": coverage(spot, DAY), "perp": coverage(perp, DAY),
                     "basis": basis, "mark4h": coverage(mark, MARK_STEP), "funding": funding},
        "archives": market["archives"], "monthly": monthly,
        "summary": {label: {mode: summarize(rows, mode) for mode in ("normal", "stress")}
                    for label, rows in grouped.items()},
        "rolling": rolling,
        "hold90": {"start": str(start90), **carry_window(millis(start90), end, spot, perp, mark, rates)},
        "hold365": {"start": str(start365), **carry_window(millis(start365), end, spot, perp, mark, rates)},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    source = json.loads(args.data.read_text(encoding="utf-8"))
    end = date.fromisoformat(source["end"])
    if end.day != 1:
        raise ValueError("screen expects the first day of a month as the exclusive UTC cutoff")
    markets = {family: assess(market, end) for family, market in source["markets"].items()}
    args.output.write_text(json.dumps({"end": str(end), "markets": markets}, indent=2) + "\n", encoding="utf-8")
    for family, report in markets.items():
        print(family, json.dumps(report["summary"]["latest12"]))


if __name__ == "__main__":
    main()
