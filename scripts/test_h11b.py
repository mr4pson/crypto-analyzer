import csv
import gzip
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from h11b import compare_trades, hourly, summarize
from h11b_depth import STEP, decode, gaps, normalize
from h11b_fetch import END, START, pages

BTC = "BTCUSDT"


class BybitTest(unittest.TestCase):
    def test_request_boundaries(self):
        for kind in ("open-interest", "kline"):
            cursor = START
            for _, _, start, n in pages(BTC, kind):
                self.assertEqual(start, cursor)
                self.assertTrue(0 < n <= (200 if kind == "open-interest" else 1000))
                cursor += n*STEP
            self.assertEqual(cursor, END)

    def test_bad_response_not_counted_as_gap(self):
        for raw in ('{"retCode":10006,"retMsg":"error"}',
                    '{"retCode":0,"result":{"category":"linear","symbol":"ETHUSDT","list":[]}}'):
            with self.assertRaises(ValueError):
                decode(raw, BTC)

    def test_duplicate_and_nonpositive_interest(self):
        rows = [dict(timestamp=str(START+i*STEP), openInterest=v)
                for i, v in [(3, "1"), (2, "0"), (1, "NaN"), (0, "2"), (0, "3")]]
        self.assertEqual(normalize(rows, "open-interest", START, 4), {START+3*STEP: (1,)})
        with self.assertRaises(ValueError):
            normalize(rows, "open-interest", START, 3)

    def test_invalid_candle_breaks_hour(self):
        rows = [[START+i*STEP, "3", "4", "1", "2", "5"] for i in range(12)]
        self.assertEqual(hourly(list(normalize(rows, "kline", START, 12).values())), [(3, 2, 60)])
        rows[2][5] = "0"
        rows[4][2] = "2"
        series = normalize(rows, "kline", START, 12)
        self.assertEqual(len(series), 10)
        self.assertEqual(hourly([series.get(START+i*STEP) for i in range(12)]), [None])

    def test_one_full_hour_per_quarter(self):
        data = {f"{y}-{m:02}": dict(joint=12 if m % 3 == 0 else 11)
                for y in (2021, 2022) for m in range(1, 13)}
        self.assertEqual(gaps(data), [])
        data["2022-03"]["joint"] = 11
        self.assertEqual(gaps(data), ["2022Q1"])

    def test_years_and_cooldown(self):
        result = summarize([(8759, BTC), (8760, BTC), (8783, BTC)])
        self.assertEqual(result["years"], {"2021": dict(raw=1, kept=1), "2022": dict(raw=2, kept=1)})

    def test_trades_without_bars(self):
        with TemporaryDirectory() as folder:
            file = Path(folder)/"data.gz"
            bars = [(1, 1, 1, 1, 2)]*288
            self.assertFalse(compare_trades(file, BTC, "2021-01-01", bars)["verified"])
            with gzip.open(file, "wt", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["timestamp", "symbol", "size"])
                for i in range(288):
                    writer.writerow([(START+i*STEP)/1000, BTC, "0.9"])
                    writer.writerow([(START+i*STEP)/1000+1, BTC, "1.1"])
            self.assertTrue(compare_trades(file, BTC, "2021-01-01", bars)["verified"])
            bars[0] = (1, 1, 1, 1, 3)
            self.assertFalse(compare_trades(file, BTC, "2021-01-01", bars)["verified"])
            bars[1] = None
            result = compare_trades(file, BTC, "2021-01-01", bars)
            self.assertEqual(result["tradesOnly"], 1)
            self.assertFalse(result["verified"])
