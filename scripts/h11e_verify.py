"""Independent pandas check: raw sample OHLCV, continuous grids and event counts."""
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys

import pandas as pd


def check_sample(file, bars):
    raw = pd.read_csv(file, usecols=["timestamp", "size", "price"], dtype={"size": str})
    if raw.timestamp.is_monotonic_decreasing:
        raw = raw.iloc[::-1]
    assert raw.timestamp.is_monotonic_increasing
    raw["size"] = raw["size"].map(Decimal)
    grouped = raw.groupby(raw.timestamp.astype("int64")//300*300000)
    expected = grouped.agg(open=("price", "first"), high=("price", "max"), low=("price", "min"),
                           close=("price", "last"), volume=("size", "sum"))
    expected.index = pd.to_datetime(expected.index, unit="ms")
    assert len(expected) == 288 and expected.eq(bars.loc[expected.index]).all().all(), file.name


def independent(symbol, stats, sample_days):
    path = Path("tmp/h11e")/(symbol+"-5m.csv")
    assert sha256(path.read_bytes()).hexdigest() == stats["csvSha256"]
    frame = pd.read_csv(path, dtype={"volume": str})
    frame.index = pd.to_datetime(frame.pop("startMs"), unit="ms")
    assert frame.index.equals(pd.date_range("2023-01-01", "2025-01-01", freq="5min", inclusive="left"))
    oi = frame.pop("oiAtStart")
    frame.volume = frame.volume.map(Decimal, na_action="ignore")
    for day in sample_days:
        check_sample(Path("tmp/h11d")/f"{symbol}{day}.csv.gz", frame)
    frame.volume = frame.volume.astype(float)
    hours = frame.resample("h")
    volume = hours.volume.sum(min_count=12).where(hours.count().min(axis=1) == 12)
    baseline = volume.shift(1).rolling(168).median()
    usable = (volume.notna() & baseline.notna()).iloc[:-1]
    sale = ((hours.close.last()/hours.open.first() <= .99) & (volume >= 2*baseline)).iloc[:-1]
    valid = oi.rolling(13).count().eq(13).shift(-12).reindex(usable.index).astype(bool)
    ratio = (oi.shift(-12)/oi).reindex(usable.index)
    assert usable.sum() == stats["usable"]
    for key, mask in [("selloff", sale), ("ordinary", ~sale)]:
        assert (usable & mask).sum() == stats[key]["hours"]
        assert (usable & mask & ~valid).sum() == stats[key]["missing"]
    groups = {}
    for key, mask in [("event", ratio <= .98), ("control", ratio >= 1)]:
        groups[key] = [(t, symbol) for t in mask[usable & sale & valid & mask].index]
        assert len(groups[key]) == stats[key]["raw"]
    return groups


def check_counts(rows, stats):
    selected = []
    for stamp, symbol in sorted(rows):
        if not selected or stamp-selected[-1][0] >= pd.Timedelta(days=1):
            selected.append((stamp, symbol))
    assert len(selected) == stats["kept"]
    for symbol, n in stats["bySymbol"].items():
        assert sum(s == symbol for _, s in selected) == n
    for y, totals in stats["years"].items():
        assert sum(t.year == int(y) for t, _ in selected) == totals["kept"]
        assert sum(t.year == int(y) for t, _ in rows) == totals["raw"]


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    report = json.loads(Path(sys.argv[1]).read_bytes())
    prior = json.loads(Path("docs/research/h11d.json").read_bytes())
    combined = {"event": [], "control": []}
    for symbol in ("BTCUSDT", "ETHUSDT"):
        for name, records in independent(symbol, report[symbol], prior[symbol]["samples"]).items():
            check_counts(records, report[symbol][name])
            combined[name].extend(records)
        print(symbol, "sample candles, OI coverage and counts verified")
    for name, records in combined.items():
        check_counts(records, report["combined"][name])
    path = Path("tmp/h11e/observations.csv")
    assert sha256(path.read_bytes()).hexdigest() == report["diagnostic"]["csvSha256"]
    observed = pd.read_csv(path, parse_dates=["hourStartUTC"])
    for label, records in combined.items():
        kept = []
        for t, s in sorted(records):
            if not kept or t-kept[-1][0] >= pd.Timedelta(days=1):
                kept.append((t, s))
        subset = observed.loc[observed.group == label]
        assert list(zip(subset.hourStartUTC.dt.tz_localize(None), subset.symbol)) == kept
    cells = observed.groupby([observed.hourStartUTC.dt.year, "symbol", "group"]).size().unstack(fill_value=0)
    assert cells.min(axis=1).sum() == report["diagnostic"]["maxPairs"]
    print("Combined counts verified")
