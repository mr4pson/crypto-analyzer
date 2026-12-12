"""Coverage and planning precision only. Never open new prices or compute trading signals."""
from datetime import date
from hashlib import sha256
import json
from math import comb, sqrt
from pathlib import Path
from statistics import NormalDist
from random import Random
import sys

from h8_archives import ASSETS, FIRST, END, dates, ms
from h8_data import ROUTES


def capacity(days, old, active, trades, sharpe):
    n = days//14
    if n < 1 or not 0 < active < old:
        raise ValueError("Need complete windows and a nondegenerate reference sample")
    p = active/old
    z = NormalDist().inv_cdf(.975)
    center = p+z*z/(2*old)
    margin = z*sqrt((p*(1-p)+z*z/(4*old))/old)
    lower, upper = [(center+sign*margin)/(1+z*z/old) for sign in (-1, 1)]
    # One-sided 5% test with 80% power under independent Gaussian increments.
    threshold = NormalDist().inv_cdf(.95)+NormalDist().inv_cdf(.8)
    years = n*14/365
    return dict(days=days, windows=n, unusedDays=days%14, expectedTrades=n*trades/old,
                expectedActive=n*p, activeRateWilson95=[lower, upper],
                expectedActiveAtLower=n*lower,
                iidChance36=sum(comb(n, i)*p**i*(1-p)**(n-i) for i in range(36, n+1)),
                minSharpe80=threshold/sqrt(years),
                powerAtOldSharpe=NormalDist().cdf(sharpe*sqrt(years)-NormalDist().inv_cdf(.95)))


def block_activity(counts, windows):
    # Resample 7 consecutive fortnights to include one 90-day lookback per block.
    rng = Random(20261212)
    spans = [counts[i:i+7] for i in range(len(counts)-6)]
    activity, trades = [], []
    for _ in range(10000):
        sample = []
        while len(sample) < windows:
            sample.extend(rng.choice(spans))
        activity.append(sum(t > 0 for t in sample[:windows]))
        trades.append(sum(sample[:windows]))
    def bounds(values):
        ordered = sorted(values)
        return [ordered[i] for i in (499, 4999, 9499)]
    return dict(active=bounds(activity), trades=bounds(trades),
                fractionMeetingActivity=sum(a >= 36 or t >= 100 for a, t in zip(activity, trades))/10000)


def summarize(root):
    all_days = dates(FIRST, END)
    months = [d for d in all_days if d.day == 1]
    depth = set(map(str, all_days))
    quotes = depth.copy()
    ticker_months = {str(d)[:7] for d in months}
    audit, digests = {}, {}
    for asset in ASSETS:
        def load(key):
            path = root/f"{asset}-{key}.json"
            raw = path.read_bytes()
            digests[path.name] = sha256(raw).hexdigest()
            return json.loads(raw)
        meta = load("metadata")
        ticker_months.intersection_update(meta["tickerMonths"])
        daily = load("bookTicker")
        quotes.difference_update(daily["missing"])
        book = load("bookDepth")
        depth.difference_update(book["missing"])
        minutes = [load(d) for d in months]
        missing = [t for m in minutes for t in m["missing"]]
        series = {}
        for name in ROUTES:
            record = load(name)
            record.pop("requests")
            series[name] = record
        audit[asset] = dict(series=series, minutes=sum(r["count"] for r in minutes),
                            missingMinutes=missing, depth=book, tickerDays=daily["count"], **meta)
    old = json.loads(Path("docs/research/h8-results.json").read_bytes())
    ref = old["stress"]["variants"][0]
    windows = len(old["windows"])
    counts = [sum(t[0] == ms(date.fromisoformat(w["start"])) for t in old["trades"]) for w in old["windows"]]
    if sum(counts) != ref["count"] or sum(c > 0 for c in counts) != ref["active"]:
        raise ValueError("H8 reference activity mismatch")
    def estimate(begin, end):
        result = capacity((end-begin).days, windows, ref["active"], ref["count"], ref["sharpe"])
        result["blockActivity"] = block_activity(counts, result["windows"])
        return result
    delivery = json.loads((root/"delivery.json").read_bytes())
    delivery = {key: [item for item in items if item] for key, items in delivery.items()}
    return dict(delivery=delivery, first=str(FIRST), endExclusive=str(END), markets=audit,
                depthCommonDays=len(depth), tickerCommonDays=len(quotes),
                tickerFirst=min(quotes, default=None), tickerLast=max(quotes, default=None),
                tickerMonths=sorted(ticker_months),
                full=estimate(FIRST, END), postH9=estimate(date(2026, 1, 1), END),
                coverageDigest=sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest())


if __name__ == "__main__":
    report = summarize(Path(sys.argv[1]))
    Path(sys.argv[2]).write_text(json.dumps(report, indent=2)+"\n", encoding="utf8")
    print(report["full"])
