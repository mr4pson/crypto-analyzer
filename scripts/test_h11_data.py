import unittest
from datetime import date
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from h11_data import aligned, inspect, key, listing, slots, STEP


DAY = date(2023, 1, 15)
BTC = "BTCUSDT"


class CoverageTest(unittest.TestCase):
    def test_previous_closed_bar_only(self):
        self.assertEqual(aligned({1}, {1}), 0)
        self.assertEqual(aligned({1}, {0}), 1)
        self.assertEqual(aligned(set(range(289)), set(range(288))), 287)

    def test_reject_duplicate_and_bad_oi(self):
        rows = [[f"2023-01-15 00:{m:02}:00", BTC, value]
                for m, value in [(0, "1"), (5, "1"), (5, "2"), (10, "nan"), (11, "1"), (15, "0")]]
        rows.append(["2023-01-15 00:20:00", "ETHUSDT", "3"])
        valid, stats = slots(rows, BTC, "metrics", DAY)
        self.assertEqual(valid, {0})
        self.assertEqual(stats, dict(valid=1, duplicates=1, invalid=4))

    def test_bad_close_and_zero_volume(self):
        start = 1673740800000
        rows = [[start+i*STEP, 1, 1, 1, 1, volume, start+(i+1)*STEP+offset]
                for i, (volume, offset) in enumerate([(1, -1), (0, -1), (1, 0)])]
        self.assertEqual(slots(rows, BTC, "klines", DAY)[0], {0})

    def test_checksum_before_read(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            name = Path(key(BTC, "metrics", DAY)).name
            (root/name).write_bytes(b"bad")
            (root/(name+".CHECKSUM")).write_text("0"*64)
            with self.assertRaisesRegex(ValueError, "Checksum"):
                inspect(root, BTC, "metrics", DAY)

    def test_pagination_and_empty_files(self):
        name = key(BTC, "metrics", DAY)
        pages = [f"<ListBucketResult><IsTruncated>{flag}</IsTruncated><Contents><Key>{name}{suffix}</Key>"
                 f"<Size>{size}</Size></Contents></ListBucketResult>"
                 for flag, suffix, size in [("true", "", 123), ("false", ".CHECKSUM", 0)]]
        with patch("h11_data.get", side_effect=pages) as fetch:
            self.assertEqual(listing(BTC, "metrics"), {name})
            self.assertIn("marker=data", fetch.call_args.args[0])
