"""Replay fixed-size maker and taker attempts against OKX spot L2 and trades."""

import argparse
from bisect import bisect_right, bisect_left
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
import math
from pathlib import Path
from statistics import mean
import tarfile
from zipfile import ZipFile

UTC = timezone.utc
DAY = timedelta(days=1)
DAY_MS = 86_400_000
MAX_GAP = 1_000
MAKER_FEE = 0.0008
TAKER_FEE = 0.001
SYMBOLS = ("BTC-USDT", "ETH-USDT")
DATES = ("2025-11-03", "2026-11-24", "2026-11-27", "2026-11-29")
# Size in USDT, one-way delay in milliseconds, waiting time in milliseconds, displayed queue multiplier.
SCENARIOS = {
    "primary": (25_000, 250, 30_000, 1),
    "size1k": (1_000, 250, 30_000, 1),
    "size100k": (100_000, 250, 30_000, 1),
    "latency1000": (25_000, 1_000, 30_000, 1),
    "wait10": (25_000, 250, 10_000, 1),
    "wait60": (25_000, 250, 60_000, 1),
    "queue2": (25_000, 250, 30_000, 2),
}


def millis(day):
    return int(datetime.combine(day, datetime.min.time(), UTC).timestamp() * 1000)


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def timing(t, delay, wait):
    return t + delay, t + 3 * delay, t + wait + 2 * delay, t + wait + 4 * delay


def apply_levels(levels, deltas):
    for raw_price, raw_qty, _ in deltas:
        price, qty = float(raw_price), float(raw_qty)
        if not (0 < price < math.inf and 0 <= qty < math.inf):
            raise ValueError("invalid L2 level")
        if qty:
            levels[price] = qty
        else:
            levels.pop(price, None)


def read_books(path, symbol, label, checkpoints):
    books, gaps = {}, []
    latest = -1
    counts = Counter()
    maximum_gap = index = 0
    asks, bids = {}, {}
    day = millis(label)

    def capture(target):
        if (latest >= day and target - latest <= MAX_GAP and bids and asks and max(bids) < min(asks)):
            books[target] = (sorted(bids.items(), reverse=True)[:400], sorted(asks.items())[:400])

    with tarfile.open(path, mode="r|gz") as tar:
        member = tar.next()
        expected = f"{symbol}-L2orderbook-400lv-{label}.data"
        if member is None or not member.isfile() or Path(member.name).name != expected:
            raise ValueError(f"unexpected book archive {path}")
        with tar.extractfile(member) as stream:
            for line in stream:
                row = json.loads(line)
                ts, action = int(row["ts"]), row["action"]
                if (row["instId"] != symbol or ts < latest or not day <= ts < day + DAY_MS
                        or action not in ("snapshot", "update") or (latest < 0 and action != "snapshot")):
                    raise ValueError(f"inconsistent order-book stream {path} at {ts}, previous {latest}")
                while index < len(checkpoints) and checkpoints[index] < ts:
                    capture(checkpoints[index])
                    index += 1
                if latest < 0:
                    first = ts
                else:
                    gap = ts - latest
                    maximum_gap = max(gap, maximum_gap)
                    if gap > MAX_GAP:
                        gaps.append((latest, ts))
                if action == "snapshot":
                    asks.clear()
                    bids.clear()
                apply_levels(asks, row["asks"])
                apply_levels(bids, row["bids"])
                counts[action] += 1
                latest = ts
        if tar.next() is not None:
            raise ValueError(f"unexpected extra archive members in {path}")
    for target in checkpoints[index:]:
        capture(target)
    return books, gaps, {"firstTs": first, "lastTs": latest, "snapshots": counts["snapshot"],
                         "updates": counts["update"], "maxUpdateGapMs": maximum_gap,
                         "gapsOver1s": len(gaps), "unusableCheckpoints": len(checkpoints) - len(books)}


def read_trades(folder, symbol, label):
    day = millis(label)
    rows, excluded_sources = [], Counter()
    digests = {}
    ids = set()
    for file_label in (label, label + DAY):
        path = folder / f"{symbol}-trades-{file_label}.zip"
        digests[path.name] = file_digest(path)
        with ZipFile(path) as archive:
            member, = archive.namelist()
            if Path(member).name != path.with_suffix(".csv").name:
                raise ValueError(f"unexpected trade archive {path}")
            with archive.open(member) as raw:
                table = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                expected = {"instrument_name", "trade_id", "side", "price", "size", "created_time", "source"}
                if set(table.fieldnames or ()) != expected:
                    raise ValueError(f"unexpected trade file fields {path}: {table.fieldnames}")
                for row in table:
                    ts = int(row["created_time"])
                    if not day <= ts < day + DAY_MS:
                        continue
                    if row["instrument_name"] != symbol or row["side"] not in ("buy", "sell"):
                        raise ValueError(f"invalid trade in {path}")
                    source = row["source"]
                    if source != "0":
                        excluded_sources[source] += 1
                        continue
                    trade_id, price, qty = int(row["trade_id"]), float(row["price"]), float(row["size"])
                    if trade_id in ids or not (0 < price < math.inf and 0 < qty < math.inf):
                        raise ValueError(f"duplicate or invalid trade in {path}")
                    ids.add(trade_id)
                    rows.append((ts, trade_id, 1 if row["side"] == "buy" else -1, price, qty))
    rows.sort()
    if not rows:
        raise ValueError(f"no regular trades for {symbol} at {label}")
    return rows, {"rows": len(rows), "excludedSources": dict(excluded_sources),
                  "firstTs": rows[0][0], "lastTs": rows[-1][0], "sha256": digests}


def sweep(levels, amount):
    quote = 0.0
    for price, available in levels:
        filled = min(available, amount)
        quote += price * filled
        amount -= filled
        if amount <= 1e-12:
            return quote, 0.0
    return quote, amount


def passive_fill(trades, side, price, amount, queue):
    filled, last_fill = 0.0, None
    for ts, _, aggressor, execution, qty in trades:
        if aggressor == side or side * (execution - price) > 0:
            continue
        if execution != price:
            queue = 0.0
        ahead = min(queue, qty)
        queue -= ahead
        increment = min(qty - ahead, amount - filled)
        if increment > 0:
            filled += increment
            last_fill = ts
        if amount - filled <= 1e-12:
            return amount, last_fill
    return filled, last_fill


def replay(t, side, case, books, trades, times, gaps, gap_ends):
    size, delay, wait, queue_factor = case
    arrival, rejection_fallback, cancel, fallback = timing(t, delay, wait)
    if any(ts not in books for ts in (t, arrival, rejection_fallback, fallback)):
        return {"invalid": "unusable checkpoint"}
    gap_index = bisect_right(gap_ends, t)
    if gap_index < len(gaps) and gaps[gap_index][0] < fallback:
        return {"invalid": "L2 update gap"}
    same, opposite = (0, 1) if side == 1 else (1, 0)
    mid = (books[t][0][0][0] + books[t][1][0][0]) / 2
    amount = size / mid
    baseline, leftover = sweep(books[arrival][opposite], amount)
    if leftover:
        return {"invalid": "taker depth", "missingFraction": leftover / amount}
    limit, ahead = books[t][same][0][0], dict(books[arrival][same])
    rejected = side * (limit - books[arrival][opposite][0][0]) >= 0
    if rejected:
        maker, last_fill = 0.0, None
        sweep_at = rejection_fallback
    else:
        begin, end = bisect_right(times, arrival), bisect_left(times, cancel)
        maker, last_fill = passive_fill(trades[begin:end], side, limit, amount, ahead.get(limit, 0) * queue_factor)
        sweep_at = fallback

    remainder = amount - maker
    quote, leftover = sweep(books[sweep_at][opposite], remainder) if remainder else (0.0, 0.0)
    if leftover:
        return {"invalid": "fallback depth", "missingFraction": leftover / amount}
    maker_quote = maker * limit
    maker_fee = maker_quote * MAKER_FEE + quote * TAKER_FEE
    taker_fee = baseline * TAKER_FEE
    p_maker = (side * (maker_quote + quote - size) + maker_fee) * 10_000 / size
    p_taker = (side * (baseline - size) + taker_fee) * 10_000 / size
    mark = (books[fallback][0][0][0] + books[fallback][1][0][0]) / 2
    return {"makerBps": p_maker, "takerBps": p_taker, "deltaBps": p_maker - p_taker,
            "makerFeeBps": maker_fee * 10_000 / size, "takerFeeBps": taker_fee * 10_000 / size,
            "passive": maker / amount, "rejected": rejected,
            "completedMs": (sweep_at if remainder else last_fill) - t,
            "passiveMarkoutBps": side * (limit - mark) * 10_000 / mid if maker else None}


def run_one(folder, symbol, day_text):
    label = date.fromisoformat(day_text)
    midnight = millis(label)
    origins = range(midnight + 300_000, midnight + DAY_MS, 300_000)
    checkpoints = set(origins)
    for t in origins:
        for _, delay, wait, _ in SCENARIOS.values():
            arrival, rejection_fallback, _, fallback = timing(t, delay, wait)
            checkpoints.update((arrival, rejection_fallback, fallback))
    path = folder / f"{symbol}-L2orderbook-400lv-{label}.tar.gz"
    books, gaps, book_audit = read_books(path, symbol, label, sorted(checkpoints))
    book_audit["sha256"] = file_digest(path)
    trades, trades_audit = read_trades(folder, symbol, label)
    times, gap_ends = [row[0] for row in trades], [end for _, end in gaps]
    rows = {
        name: [replay(t, side, case, books, trades, times, gaps, gap_ends) | {"time": t, "side": side}
               for t in origins for side in (1, -1)]
        for name, case in SCENARIOS.items()
    }
    print(f"{symbol} {label}: {book_audit['updates']} updates, {len(trades)} trades", flush=True)
    return {"symbol": symbol, "day": day_text, "book": book_audit, "trades": trades_audit, "attempts": rows}


def quantile(values, p):
    values = sorted(values)
    index = (len(values) - 1) * p
    lower, upper = math.floor(index), math.ceil(index)
    return values[lower] + (values[upper] - values[lower]) * (index - lower)


def summarize(rows):
    valid = [row for row in rows if "invalid" not in row]
    result = {"attempts": len(rows), "paired": len(valid),
              "invalid": dict(Counter(row["invalid"] for row in rows if "invalid" in row))}
    if not valid:
        return result
    count = len(valid)
    passive = sum(row["passive"] for row in valid)
    result.update({
        "takerMeanBps": mean(row["takerBps"] for row in valid), "makerMeanBps": mean(row["makerBps"] for row in valid),
        "deltaMeanBps": mean(row["deltaBps"] for row in valid),
        "takerP95Bps": quantile((row["takerBps"] for row in valid), 0.95),
        "makerP95Bps": quantile((row["makerBps"] for row in valid), 0.95),
        "deltaP95Bps": quantile((row["deltaBps"] for row in valid), 0.95),
        "makerFeeMeanBps": mean(row["makerFeeBps"] for row in valid),
        "takerFeeMeanBps": mean(row["takerFeeBps"] for row in valid),
        "passiveShare": passive / count,
        "fullPassive": sum(row["passive"] == 1 for row in valid) / count,
        "partialPassive": sum(0 < row["passive"] < 1 for row in valid) / count,
        "zeroPassive": sum(row["passive"] == 0 for row in valid) / count,
        "postOnlyRejected": sum(row["rejected"] for row in valid) / count,
        "makerMedianCompletionMs": quantile((row["completedMs"] for row in valid), 0.5),
        "passiveMarkoutBps": math.fsum(row["passive"] * row["passiveMarkoutBps"]
                                       for row in valid if row["passive"]) / passive if passive else None,
    })
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args()
    inputs = [(args.folder, symbol, label) for symbol in SYMBOLS for label in DATES]
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        daily = list(pool.map(run_one, *zip(*inputs)))
    by_symbol = {
        symbol: {name: summarize([row for day in daily if day["symbol"] == symbol for row in day["attempts"][name]])
                 for name in SCENARIOS}
        for symbol in SYMBOLS
    }
    for day in daily:
        day["summary"] = {name: summarize(rows) for name, rows in day["attempts"].items()}
        # Keep fully auditable paired observations for the main scenario.
        day["attempts"] = day["attempts"]["primary"]
    report = {"scenarios": SCENARIOS, "bySymbol": by_symbol, "daily": daily}
    args.output.write_text(json.dumps(report, separators=(",", ":")) + "\n", encoding="utf-8")
    for symbol, stats in by_symbol.items():
        print(symbol, json.dumps(stats["primary"]))


if __name__ == "__main__":
    main()
