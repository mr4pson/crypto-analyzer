from datetime import date
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from h11c import build
from h11e import boundary, checked_day, matching_capacity, summarize
from h11e_build import read, seal


class ContinuousTapeTest(unittest.TestCase):
    def test_reverse_with_ties_and_midnight(self):
        header = ["timestamp", "symbol", "size", "price", "trdMatchID"]
        rows = [[str(t), "BTCUSDT", "1", str(p), uid] for t, p, uid in
                [("86399.9999", 4, "d"), ("86399.9999", 3, "c"), (0, 2, "b"), (0, 1, "a")]]
        bars, stats = build(iter([header]+rows), 0, "BTCUSDT", boundaries=True)
        self.assertEqual((stats["firstId"], stats["lastId"]), ("a", "d"))
        self.assertEqual((bars[0][0], bars[-1][3]), (1, 4))
        self.assertEqual(boundary(stats, dict(first="86400", firstId="e")), Decimal("0.0001"))
        self.assertEqual(boundary(stats, dict(first="86700", firstId="e")), Decimal("300.0001"))
        for t, uid in [("86400", "d"), ("86399", "e"), ("86399.9999", "e")]:
            with self.assertRaises(ValueError):
                boundary(stats, dict(first=t, firstId=uid))

    def test_checkpoint_corruption(self):
        with TemporaryDirectory() as folder:
            file = Path(folder)/"test.json"
            seal(file, {"price": Decimal("123.45")})
            self.assertEqual(read(file)["price"], "123.45")
            file.write_bytes(file.read_bytes().replace(b"123", b"124"))
            with self.assertRaises(ValueError):
                read(file)

    def test_matching_capacity_without_replacement(self):
        groups = dict(event=[(0, "ETHUSDT"), (0, "BTCUSDT"), (24, "BTCUSDT")],
                      control=[(0, "BTCUSDT"), (24, "ETHUSDT"), (8760, "BTCUSDT")])
        with TemporaryDirectory() as folder:
            bound = matching_capacity(groups, Path(folder)/"obs.csv")
            self.assertEqual(bound["maxPairs"], 1)
            self.assertEqual(bound["cells"]["2023-BTCUSDT"], dict(event=2, control=1))

    def test_no_filling_and_day_identity(self):
        day = date(2023, 1, 1)
        data = dict(day=str(day), symbol="BTCUSDT", sha256="digest",
                    stats=dict(first="1672531200", last="1672617599", trades=300, empty=1),
                    bars=[None]+[["1", "2", "1", "2", "0.1"]]*287)
        bars = checked_day(data, day, "BTCUSDT", "digest")
        self.assertIsNone(bars[0])
        self.assertEqual(bars[-1][-1], Decimal("0.1"))
        for invalid in [dict(symbol="ETHUSDT"), dict(day="2023-01-02"), dict(sha256="other"),
                        dict(stats=dict(data["stats"], last="1672617600")), dict(bars=data["bars"][1:])]:
            with self.assertRaises(ValueError):
                checked_day(dict(data, **invalid), day, "BTCUSDT", "digest")

    def test_interval_spans_new_year_and_leap_day(self):
        result = summarize([(8759, "BTCUSDT"), (8760, "ETHUSDT"), (8783, "ETHUSDT"),
                            (17542, "BTCUSDT")])
        self.assertEqual(result["years"]["2024"], dict(raw=3, kept=2))
        self.assertEqual(result["kept"], 3)
