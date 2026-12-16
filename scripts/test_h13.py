"""Unit tests for the H13 MOEX FORTS data audit."""

import unittest

from h13 import (
    build_front_schedule,
    calendar_gaps,
    contract_roll_index,
    evaluate_benchmarks,
    evaluate_perpetual,
    implied_multipliers,
    is_valid_bar,
)

COLS = [
    "TRADEDATE",
    "OPEN",
    "LOW",
    "HIGH",
    "CLOSE",
    "OPENPOSITIONVALUE",
    "VALUE",
    "VOLUME",
    "OPENPOSITION",
    "SETTLEPRICE",
    "SWAPRATE",
    "WAPRICE",
    "NUMTRADES",
    "ASSETCODE",
    "SWAPRATE_CURR",
]


def make_row(dt: str, close: float = 100.0, vol: float = 10.0, mult: float = 1000.0, swap: float | None = 0.0) -> list:
    return [
        dt,
        close,
        close - 1,
        close + 1,
        close,
        50 * close * mult,  # OPENPOSITIONVALUE
        vol * close * mult,  # VALUE
        vol,
        50,  # OPENPOSITION
        close,  # SETTLEPRICE
        swap,
        close,  # WAPRICE
        100,  # NUMTRADES
        "BR",
        "RUB" if swap is not None else None,
    ]


class TestH13Audit(unittest.TestCase):
    def test_rollover_occurs_two_trading_days_before_lsttrade(self) -> None:
        cal = ["2024-01-10", "2024-01-11", "2024-01-12", "2024-01-15", "2024-01-16", "2024-01-17"]
        # LSTTRADE on 2024-01-16 (idx 4) => roll_idx = 2 (2024-01-12)
        self.assertEqual(contract_roll_index("2024-01-16", cal), 2)
        self.assertEqual(contract_roll_index("2027-01-15", cal), len(cal))

        c1 = {
            "secid": "BRF4",
            "description": {"LSTTRADE": "2024-01-16"},
            "columns": COLS,
            "data": [make_row(d) for d in cal[:5]],
        }
        c2 = {
            "secid": "BRG4",
            "description": {"LSTTRADE": "2024-02-16"},
            "columns": COLS,
            "data": [make_row(d) for d in cal],
        }
        front, rolls = build_front_schedule([c1, c2], cal)
        self.assertEqual([c["secid"] for c in front if c], ["BRF4", "BRF4", "BRG4", "BRG4", "BRG4", "BRG4"])
        self.assertEqual(len(rolls), 1)
        self.assertEqual(rolls[0]["date"], "2024-01-12")
        self.assertTrue(rolls[0]["outgoingValid"])
        self.assertTrue(rolls[0]["incomingValid"])

    def test_implied_multipliers_agree_for_usd_quoted_contract(self) -> None:
        row = dict(zip(COLS, make_row("2024-01-10", close=80.0, vol=100.0, mult=920.5)))
        m_oi, m_val = implied_multipliers(row)
        self.assertAlmostEqual(m_oi, 920.5, places=6)
        self.assertAlmostEqual(m_val, 920.5, places=6)

    def test_invalid_bar_detected(self) -> None:
        bad = dict(zip(COLS, make_row("2024-01-10", vol=0.0)))
        self.assertFalse(is_valid_bar(bad))

    def test_calendar_gaps_detects_suspension(self) -> None:
        gaps = calendar_gaps(["2022-02-25", "2022-03-24", "2022-03-25"])
        self.assertEqual(gaps, [{"from": "2022-02-25", "to": "2022-03-24", "calendarDays": 27}])

    def test_perpetual_and_benchmark_gates(self) -> None:
        cal = ["2024-01-03", "2024-01-04"]
        perp = {
            "secid": "GLDRUBF",
            "description": {"UNIT": "RUB"},
            "columns": COLS,
            "data": [make_row(d, close=7000.0, vol=1000.0, mult=100.0, swap=1.25) for d in cal],
        }
        res = evaluate_perpetual("GLDRUBF", perp, cal)
        self.assertTrue(res["passed"])
        self.assertEqual(res["holdout"]["swapratePresentPct"], 100.0)

        bench = evaluate_benchmarks(
            {"RUSFAR": {"columns": ["TRADEDATE", "CLOSE"], "data": [["2024-01-03", 16.0], ["2024-01-04", 16.1]]}},
            cal,
        )
        self.assertTrue(bench["RUSFAR"]["passed"])


if __name__ == "__main__":
    unittest.main()
