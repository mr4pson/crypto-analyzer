import unittest
from h8_archives import minute_grid
from h8_capacity import capacity, block_activity
from h8_coverage import grid


class CapacityChecks(unittest.TestCase):
    def test_minute_gaps_and_header(self):
        self.assertEqual(minute_grid(b"open_time,price\n0,ignored\n120000,ignored", 0, 180000),
                         {"count": 2, "missing": [60000]})

    def test_duplicate_or_off_grid(self):
        for raw in [b"0,x\n0,x", b"1,x", b"60000,x"]:
            with self.assertRaises(ValueError):
                minute_grid(raw, 0, 60000)

    def test_funding_tolerance_does_not_hide_duplicates(self):
        r = grid([0, 1005, 1006, 2030], 0, 2000, 1000, 10)
        self.assertEqual(r["missing"], [2000])
        self.assertEqual(r["extra"], [1006, 2030])
        self.assertEqual(r["jitterMs"], 5)

    def test_calendar_remainder(self):
        result = capacity(334, 39, 17, 19, .306)
        self.assertEqual(result["windows"], 23)
        self.assertEqual(result["unusedDays"], 12)
        self.assertEqual(result["iidChance36"], 0)
        self.assertLess(result["powerAtOldSharpe"], .1)

    def test_activity_or_trade_count(self):
        self.assertEqual(block_activity([1]*39, 36)["fractionMeetingActivity"], 1)
        self.assertEqual(block_activity([5]*39, 20)["fractionMeetingActivity"], 1)
        self.assertEqual(block_activity([0]*39, 102)["fractionMeetingActivity"], 0)

    def test_precision_increases_with_horizon(self):
        a, b = [capacity(d, 39, 17, 19, .306) for d in (334, 1430)]
        self.assertGreater(a["minSharpe80"], b["minSharpe80"])
        self.assertLess(a["powerAtOldSharpe"], b["powerAtOldSharpe"])
