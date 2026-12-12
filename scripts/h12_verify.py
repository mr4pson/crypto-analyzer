"""Reconcile H12 signals and cash flows from monthly source rows with Decimal."""
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal as D
import json
from pathlib import Path
import sys

from h12_data import ROOT, START, END, HOUR, rows


def read(symbol, calendar):
    series = {}
    for kind, months in calendar.items():
        tape = series[kind] = {}
        for month in months:
            for r in rows(symbol, kind, month):
                t = int(r[0])
                if kind == "spot" and month >= "2025-01":
                    t //= 1000
                if kind == "funding":
                    tape[round(t/HOUR)*HOUR] = D(r[2])
                elif kind == "mark" or (D(r[7]) > 0 and int(r[8]) > 0):
                    tape[t] = tuple(D(r[i]) for i in (1, 2, 4, 7))
    return (series[k] for k in ("spot", "perp", "mark", "funding"))


def verify(report):
    cohort = json.loads((ROOT/"universe.json").read_bytes())
    expected = defaultdict(list)
    for deal in report["deals"]:
        expected[deal["symbol"]].append(deal)
    n, complete, failures = 0, 0, []
    for s, calendar in cohort["selected"].items():
        spot, perp, mark, rates = read(s, calendar)
        # Original unpatched tape should have the same signals and P&L.
        entries = []
        for t in range(START, END-169*HOUR, 24*HOUR):
            if entries and t-entries[-1][0] < 168*HOUR:
                continue
            window = range(t-24*HOUR, t, HOUR)
            paid = sum(rates[h+HOUR] for h in window if h+HOUR in rates)
            if t not in rates or paid < D(".0015"):
                continue
            if all(all(h in leg for h in window) and sum(leg[h][3] for h in window) >= 1000000
                   for leg in (spot, perp)):
                entries.append((t, paid))
        for (t, paid), d in zip(entries, expected[s], strict=True):
            n += 1
            assert datetime.fromtimestamp(t/1000, timezone.utc).strftime("%Y-%m-%dT%HZ") == d["signal"]
            assert abs(paid-D(str(d["past"]))) < D("1e-12")
            a, b = t+HOUR, t+169*HOUR
            missing = next((x for x in range(a, b+1, HOUR) if any(x not in v for v in (spot, perp, mark))), None)
            if missing:
                assert d["incomplete"] == datetime.fromtimestamp(missing/1000, timezone.utc).strftime("%Y-%m-%dT%HZ")
                continue
            complete += 1
            amount = D(1000)/(3*spot[a][0])
            receipts = {h: amount*mark[h-HOUR][2]*rate for h, rate in rates.items() if a < h <= b}
            assert len(receipts) == d["payments"]
            for scale, key, reserve in [(1, "net", "normal"), (2, "doubled", "stress")]:
                cash = D(0)
                for h, sign in ((a, -1), (b, 1)):
                    cash += amount*spot[h][0]*(sign-D(".002")*scale)
                    cash += amount*perp[h][0]*(-sign-D(".0016")*scale)
                result = (cash+sum(receipts.values()))/1000-D(".03")*7/365
                assert abs(result-D(str(d[key]))) < D("1e-12")
                margin = D(1000)*2/3-amount*scale*(D(".002")*spot[a][0]+D(".0016")*perp[a][0])
                minimum = margin
                for x in range(a, b+1, HOUR):
                    margin += receipts.get(x, 0)
                    high = mark[x][int(x != b)]
                    available = margin-amount*(high-perp[a][0])-D(".01")*high*amount
                    minimum = min(minimum, available)
                assert abs(minimum-D(str(d[reserve]))) < D("1e-8")
                if minimum <= 0 and scale == 2:
                    failures.append(s)
    assert n == len(report["deals"]) and complete == report["summary"]["complete"]
    print("Verified signals", n, "complete cash flows", complete, "reserve breaches", failures)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    verify(json.loads(Path(sys.argv[1]).read_bytes()))
