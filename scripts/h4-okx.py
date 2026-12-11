"""Audit OKX history and screen a fixed-quantity spot/perp carry trade."""

import argparse
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import hashlib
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
SPOT_TAKER = 0.001
PERP_TAKER = 0.0005
SLIPPAGE = 0.0005
BTC_RARE_START = date(2023, 4, 1)
BTC_RARE_END = date(2026, 12, 1)
LOOKBACK_DAYS = 90
HOLD_DAYS = 365
MARGIN_MULTIPLE = 2
MARGIN_RESERVE = 0.05
MARGIN_EXIT = 0.25
CAPITAL_HURDLE = 0.03
CAPITAL_SCENARIOS = (0.0, CAPITAL_HURDLE, 0.05)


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


def round_trip(spot_open, perp_open, spot_exit, perp_exit, funding, cost_scale, margin_multiple=1):
    slip = SLIPPAGE * cost_scale
    spot_fee = SPOT_TAKER * cost_scale
    perp_fee = PERP_TAKER * cost_scale
    buy_spot, sell_spot = spot_open * (1 + slip), spot_exit * (1 - slip)
    sell_perp, buy_perp = perp_open * (1 - slip), perp_exit * (1 + slip)
    fees = (buy_spot + sell_spot) * spot_fee + (sell_perp + buy_perp) * perp_fee
    basis = (spot_exit - spot_open) + (perp_open - perp_exit)
    slippage = slip * (spot_open + spot_exit + perp_open + perp_exit)
    capital = buy_spot * (1 + spot_fee) + margin_multiple * perp_open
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
        start_perp_fill = perp_open * (1 - SLIPPAGE * scale)
        initial_margin = perp_open - start_perp_fill * PERP_TAKER * scale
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


def rare_entry_yield(day, spot, perp, rates):
    previous_spot, previous_perp = spot[day - DAY][3], perp[day - DAY][3]
    trailing = math.fsum(rates[ts] for ts in range(day - LOOKBACK_DAYS * DAY, day, STANDARD_FUNDING))
    funding_projection = trailing * HOLD_DAYS / LOOKBACK_DAYS * previous_perp
    return round_trip(previous_spot, previous_perp, previous_spot, previous_perp,
                      funding_projection, 2, MARGIN_MULTIPLE)["net"]


def rare_trade(start, cutoff, spot, perp, mark, rates, cost_scale, projected_yield):
    maturity = start + HOLD_DAYS * DAY
    end = min(maturity, cutoff)
    reason = "maturity" if maturity <= cutoff else "cutoff"
    slip, perp_fee = SLIPPAGE * cost_scale, PERP_TAKER * cost_scale
    spot_open, perp_open = spot[start][0], perp[start][0]
    initial_margin = MARGIN_MULTIPLE * perp_open
    short_fill = perp_open * (1 - slip)
    short_balance = initial_margin + short_fill * (1 - perp_fee)
    accrued = 0.0
    minimum = math.inf
    trigger = None
    settlements = 0
    for ts in range(start, end, MARK_STEP):
        if ts >= end:
            break
        if ts > start and ts in rates:
            accrued += mark[ts - MARK_STEP][3] * rates[ts]
            settlements += 1
        high = mark[ts][1]
        buffer = (short_balance + accrued - high * (1 + MARGIN_RESERVE)) / initial_margin
        minimum = min(minimum, buffer)
        if buffer <= MARGIN_EXIT and trigger is None:
            trigger = ts + MARK_STEP
            next_open = ((trigger + DAY - 1) // DAY) * DAY
            if next_open < end or (next_open == end and reason == "cutoff"):
                end, reason = next_open, "margin"

    spot_exit, perp_exit = spot[end][0], perp[end][0]
    exit_fill = perp_exit * (1 + slip)
    closing_buffer = (short_balance + accrued - exit_fill * (1 + perp_fee)
                      - perp_exit * MARGIN_RESERVE) / initial_margin
    minimum = min(minimum, closing_buffer)
    days = (end - start) // DAY
    pnl = round_trip(spot_open, perp_open, spot_exit, perp_exit, accrued, cost_scale, MARGIN_MULTIPLE)
    capital = {}
    for rate in CAPITAL_SCENARIOS:
        hurdle = (1 + rate) ** (days / HOLD_DAYS) - 1
        capital[f"{rate:.0%}"] = {
            "cost": hurdle,
            "netMinusCost": pnl["net"] - hurdle,
            "vsCash": (1 + pnl["net"]) / (1 + hurdle) - 1,
        }
    return {
        "entry": stamp(start), "exit": stamp(end), "days": days, "exitReason": reason,
        "entryYield": projected_yield, "settlements": settlements, "minMarginBuffer": minimum,
        "marginTriggerTime": stamp(trigger) if trigger is not None else None,
        "marginOk": minimum > 0, **pnl, "capital": capital,
    }


def rare_path(dates, end, spot, perp, mark, rates, cost_scale, unconditional=False):
    trades, decisions = [], []
    occupied_through = -1
    for day in dates:
        if day <= occupied_through:
            decisions.append({"date": stamp(day), "action": "occupied"})
            continue
        projected = rare_entry_yield(day, spot, perp, rates)
        enter = unconditional or projected > CAPITAL_HURDLE
        decisions.append({"date": stamp(day), "entryYield": projected, "action": "enter" if enter else "cash"})
        if enter:
            trade = rare_trade(day, end, spot, perp, mark, rates, cost_scale, projected)
            trades.append(trade)
            occupied_through = day + trade["days"] * DAY
            if not trade["marginOk"]:
                break

    margin_ok = all(row["marginOk"] for row in trades)
    relative = {
        scenario: math.prod(1 + row["capital"][scenario]["vsCash"] for row in trades) - 1 if margin_ok else None
        for scenario in (f"{rate:.0%}" for rate in CAPITAL_SCENARIOS)
    }
    completed = [row for row in trades if row["exitReason"] == "maturity" and row["marginOk"]]
    hurdle_key = f"{CAPITAL_HURDLE:.0%}"
    return {
        "decisions": decisions, "trades": trades,
        "daysInvested": sum(row["days"] for row in trades),
        "completed365": len(completed),
        "positiveCompleted365": sum(row["capital"][hurdle_key]["vsCash"] > 0 for row in completed),
        "marginOk": margin_ok, "vsCash": relative,
    }


def assess_rare_btc(market, end_day):
    if end_day != BTC_RARE_END:
        raise ValueError("BTC rare-entry evaluation requires the preregistered 2026-12-01 cutoff")
    start, end = millis(BTC_RARE_START), millis(end_day)
    spot, perp = (prices(market[kind], end, DAY) for kind in ("spot", "perp"))
    mark = prices(market["mark"], end - MARK_STEP, MARK_STEP)
    rates, _ = funding_data(market["archiveRates"], market["recent"], end)
    funding_start = start - LOOKBACK_DAYS * DAY
    expected = set(range(funding_start, end, STANDARD_FUNDING))
    if expected != {ts for ts in rates if ts >= funding_start}:
        raise ValueError("unmatched funding slots in the preregistered period or warmup")
    if any(ts not in spot or ts not in perp for ts in range(start - DAY, end + 1, DAY)):
        raise ValueError("missing UTC spot or perp open/close")
    if any(ts not in mark for ts in range(start, end, MARK_STEP)):
        raise ValueError("missing 4H mark candle")

    dates = [millis(day) for day in month_starts(BTC_RARE_START, end_day) if day < end_day]
    result = {}
    for mode, cost in (("normal", 1), ("stress", 2)):
        result[mode] = {
            "rare": rare_path(dates, end, spot, perp, mark, rates, cost),
            "always": rare_path(dates, end, spot, perp, mark, rates, cost, unconditional=True),
        }
    primary = result["stress"]["rare"]
    hurdle_key = f"{CAPITAL_HURDLE:.0%}"
    excess = primary["vsCash"][hurdle_key]
    checks = {"positiveVsCash": excess is not None and excess > 0,
              "twoPositiveYears": primary["positiveCompleted365"] >= 2, "marginOk": primary["marginOk"]}
    return {"start": str(BTC_RARE_START), "end": str(end_day), "checks": checks, "go": all(checks.values()),
            "scheduledChecks": len(dates), **result}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--btc-rare", action="store_true", help="run the preregistered BTC rare-entry experiment")
    args = parser.parse_args()
    snapshot = args.data.read_bytes()
    source = json.loads(snapshot)
    end = date.fromisoformat(source["end"])
    if end.day != 1:
        raise ValueError("screen expects the first day of a month as the exclusive UTC cutoff")
    if args.btc_rare:
        result = assess_rare_btc(source["markets"]["BTC-USDT"], end)
        result["inputSha256"] = hashlib.sha256(snapshot).hexdigest()
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"checks": result["checks"], "stressVsCash": result["stress"]["rare"]["vsCash"]}))
        return
    markets = {family: assess(market, end) for family, market in source["markets"].items()}
    args.output.write_text(json.dumps({"end": str(end), "markets": markets}, indent=2) + "\n", encoding="utf-8")
    for family, report in markets.items():
        print(family, json.dumps(report["summary"]["latest12"]))


if __name__ == "__main__":
    main()
