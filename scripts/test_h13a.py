"""Unit tests for H13a MOEX FORTS CTA simulation."""

import unittest

from h13a import (
    block_bootstrap_ci,
    build_signal_series,
    compute_rf_daily_returns,
    compute_signal_and_vol,
    compute_target_notionals,
    randomize_sign_blocks,
    simulate_portfolio,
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


def bar(dt: str, o: float, c: float, mult: float = 1000.0) -> list:
    return [dt, o, min(o, c), max(o, c), c, 100 * c * mult, 10 * c * mult, 10, 100, c, 0.0, c, 50, "BR", None]


def make_contract(secid: str, lsttrade: str, rows: list[list]) -> dict:
    return {
        "secid": secid,
        "lsttrade": lsttrade,
        "by_date": {r[0]: dict(zip(COLS, r)) for r in rows},
    }


class TestH13a(unittest.TestCase):
    def test_signal_series_ignores_rollover_price_jump(self) -> None:
        cal = ["2024-01-10", "2024-01-11", "2024-01-12", "2024-01-15"]
        # Old contract stays flat at 100; new contract trades at 120 (20% contango jump)
        c1 = make_contract("BRF4", "2024-01-16", [bar("2024-01-10", 100, 100), bar("2024-01-11", 100, 100), bar("2024-01-12", 100, 100)])
        c2 = make_contract("BRG4", "2024-02-16", [bar("2024-01-12", 120, 120), bar("2024-01-15", 120, 120)])
        front = [c1, c1, c2, c2]
        s_rets, l_rets = build_signal_series(front, cal)
        self.assertEqual(s_rets, [None, 0.0, 0.0, 0.0])
        self.assertEqual(l_rets, [None, 0.0, 0.0, 0.0])

    def test_no_lookahead_in_signal_and_vol(self) -> None:
        # Huge move on index 25 must NOT change signal as of index 24
        s = [None] + [0.01] * 24 + [-0.90]
        l = [None] + [0.01] * 24 + [-2.0]
        res = compute_signal_and_vol(s, l, as_of_idx=24, lookback=20, vol_window=20)
        self.assertIsNotNone(res)
        assert res is not None
        self.assertEqual(res[0], 1)

    def test_exact_ruble_vm_and_fx_multiplier_neutrality(self) -> None:
        # Price stays 100 USD, while USD/RUB multiplier doubles from 1000 to 2000:
        # FORTS variation margin must be 0 RUB (no bogus FX revaluation of notional!)
        cal = ["2024-01-08", "2024-01-09"]  # Mon, Tue (same week => no rebalance on Tue)
        c1 = make_contract("BRF4", "2024-02-01", [bar("2024-01-08", 100, 100, mult=1000.0), bar("2024-01-09", 100, 100, mult=2000.0)])
        res = simulate_portfolio(
            calendar=cal,
            rusfar_pct=[0.0, 0.0],
            rf_daily=[0.0, 0.0],
            series_fronts={"MIX": [c1, c1]},
            series_signals={"MIX": ([None, 0.0], [None, 0.0])},
            start_idx=0,
            end_idx=1,
            cost_bps=0.0,
            strategy_mode="mix_bh",
            initial_capital=1_000_000.0,
        )
        self.assertAlmostEqual(res["metrics"]["finalEquityRub"], 1_000_000.0, places=6)

    def test_rusfar_calendar_accrual_over_weekend(self) -> None:
        # Fri -> Mon = 3 calendar days at 18.25% => 0.1825 * 3 / 365 = 0.0015
        rf = compute_rf_daily_returns(["2024-01-12", "2024-01-15"], [18.25, 18.25])
        self.assertAlmostEqual(rf[1], 0.0015, places=10)

    def test_target_notionals_respect_single_and_gross_caps(self) -> None:
        dirs = {f"A{i}": 1 for i in range(7)}
        vols = {f"A{i}": 0.05 for i in range(7)}
        notionals = compute_target_notionals(1_000_000.0, dirs, vols, target_vol=0.20)
        self.assertLessEqual(sum(abs(v) for v in notionals.values()), 2_000_000.0 + 1e-6)
        for v in notionals.values():
            self.assertLessEqual(abs(v), 500_000.0 + 1e-6)

    def test_randomize_sign_blocks_preserves_length_and_flip_count(self) -> None:
        seq = [1, 1, 1, -1, -1, 1, 1, -1]
        out = randomize_sign_blocks({"BR": seq}, seed=42)["BR"]
        self.assertEqual(len(out), len(seq))
        flips_orig = sum(1 for a, b in zip(seq, seq[1:]) if a != b)
        flips_rand = sum(1 for a, b in zip(out, out[1:]) if a != b)
        self.assertEqual(flips_rand, flips_orig)

    def test_block_bootstrap_positive_series(self) -> None:
        dates = [f"2024-{m:02d}-01" for m in range(1, 13)]
        ci = block_bootstrap_ci(dates, [0.001] * 12, repeats=500, seed=1)
        self.assertAlmostEqual(ci["ci90LowBps"], 10.0, places=6)
        self.assertAlmostEqual(ci["ci90HighBps"], 10.0, places=6)


if __name__ == "__main__":
    unittest.main()
