"""Unit tests for H13b multi-horizon CTA ensemble, 10:10 MSK execution override,
collateral efficiency, RF annual tax with loss carryforward, and historical ticker handling."""

from __future__ import annotations

import math
import unittest

from h13b import (
    apply_rf_annual_tax,
    build_front_schedule_h13b,
    compute_ensemble_signal_and_vol,
    compute_ensemble_target_notionals,
    randomize_conviction_blocks,
    simulate_ensemble,
)
from h13b_data import candidate_contracts_2013_2020, extract_1010_execution, row_matches_asset


def _make_contract(secid: str, lsttrade: str | None, rows: list[tuple[str, float, float, float]]) -> dict:
    """Create a synthetic FORTS contract with `(date, open, close, mult)` rows."""
    cols = ["TRADEDATE", "SECID", "OPEN", "HIGH", "LOW", "CLOSE", "SETTLEPRICE", "VALUE", "VOLUME", "OPENPOSITION", "OPENPOSITIONVALUE", "WAPRICE"]
    data = []
    for dt, o, c, m in rows:
        hi = max(o, c)
        lo = min(o, c)
        op = 1000.0
        opv = op * c * m
        vol = 500.0
        val = vol * c * m
        data.append([dt, secid, o, hi, lo, c, c, val, vol, op, opv, c])
    return {
        "secid": secid,
        "assetCode": "TEST",
        "description": {"LSTTRADE": lsttrade} if lsttrade else {},
        "effectiveLsttrade": lsttrade or rows[-1][0],
        "lsttradeSource": "description" if lsttrade else "last_active_date",
        "columns": cols,
        "data": data,
    }


class TestH13b(unittest.TestCase):
    def test_candidate_contracts_2013_2020(self) -> None:
        cands = {(ac, base, yr) for ac, base, yr in candidate_contracts_2013_2020()}
        self.assertIn(("BR", "BRM4", 2014), cands)
        self.assertIn(("Si", "SiZ8", 2018), cands)
        self.assertIn(("Si", "SiH9", 2019), cands)
        self.assertIn(("BR", "BRF0", 2020), cands)

    def test_row_matches_asset_handles_empty_assetcode(self) -> None:
        self.assertTrue(row_matches_asset({"ASSETCODE": None, "SHORTNAME": "BR-5.14"}, "BR"))
        self.assertTrue(row_matches_asset({"ASSETCODE": "", "SHORTNAME": "GOLD-6.14"}, "GOLD"))
        self.assertFalse(row_matches_asset({"ASSETCODE": None, "SHORTNAME": "GOLD-6.14"}, "BR"))
        self.assertTrue(row_matches_asset({"ASSETCODE": "Si", "SHORTNAME": "Si-6.14"}, "Si"))

    def test_extract_1010_execution_priority(self) -> None:
        cols = ["open", "close", "high", "low", "value", "volume", "begin", "end"]
        bars = [
            [91.0, 91.2, 91.3, 91.0, 0, 100, "2024-01-08 08:50:00", "2024-01-08 08:59:59"],
            [91.4, 91.6, 91.7, 91.3, 0, 5000, "2024-01-08 10:00:00", "2024-01-08 10:09:59"],
            [91.65, 91.8, 91.9, 91.6, 0, 8000, "2024-01-08 10:10:00", "2024-01-08 10:19:59"],
        ]
        res = extract_1010_execution(cols, bars)
        self.assertAlmostEqual(res["execPrice"], 91.65)
        self.assertEqual(res["source"], "10:10_open")

        # Fallback to 10:00 close if 10:10 bar is missing
        res2 = extract_1010_execution(cols, bars[:2])
        self.assertAlmostEqual(res2["execPrice"], 91.6)
        self.assertEqual(res2["source"], "10:00_close")

    def test_ensemble_conviction_and_zero_flat_budget(self) -> None:
        # 60 positive days then 20 negative days (bigger magnitude so L=20 is negative, L=60 is positive)
        simples = [0.005] * 40 + [-0.008] * 20
        logs = [math.log(1.0 + r) for r in simples]
        # Lookbacks (20, 40, 60): L=20 -> -0.16 (<0), L=40 -> +20*0.005 - 20*0.008 = -0.06 (<0), L=60 -> +40*0.005 - 20*0.008 > 0
        sv = compute_ensemble_signal_and_vol(simples, logs, len(simples) - 1, lookbacks=(20, 40, 60), vol_window=20)
        self.assertIsNotNone(sv)
        assert sv is not None
        conv, ann_vol = sv
        # Signs: (-1, -1, +1) -> mean = -1/3; constant last-20 returns hit VOL_FLOOR=0.05
        self.assertAlmostEqual(conv, -1.0 / 3.0, places=9)
        self.assertAlmostEqual(ann_vol, 0.05, places=9)

        # Ensure c_i == 0 does NOT inflate other asset's notional (divides by K_eligible = 2, not 1)
        notionals = compute_ensemble_target_notionals(
            equity=10_000_000.0,
            convictions={"A": 1.0, "B": 0.0},
            ann_vols={"A": 0.20, "B": 0.20},
            target_vol=0.20,
        )
        # Expected for A: 1.0 * (10M * 0.20 / 2) / 0.20 = 5,000,000 (not 10,000,000!)
        self.assertAlmostEqual(notionals["A"], 5_000_000.0, places=4)
        self.assertEqual(notionals["B"], 0.0)

    def test_lsttrade_fallback_builds_schedule(self) -> None:
        cal = ["2014-06-11", "2014-06-12", "2014-06-13", "2014-06-16", "2014-06-17"]
        c1 = _make_contract("SiM4_2014", None, [(d, 34000, 34100, 1.0) for d in cal[:4]])
        c2 = _make_contract("SiU4_2014", "2014-09-15", [(d, 34500, 34600, 1.0) for d in cal])
        front, rolls = build_front_schedule_h13b([c1, c2], cal, min_start="2014-01-01")
        # c1 effectiveLsttrade = 2014-06-16 (index 3), roll_idx = 3 - 2 = 1 (2014-06-12)
        self.assertEqual(front[0]["secid"], "SiM4_2014")
        self.assertEqual(front[1]["secid"], "SiU4_2014")
        self.assertEqual(len(rolls), 1)
        self.assertEqual(rolls[0]["date"], "2014-06-12")

    def test_execution_override_and_collateral_eff(self) -> None:
        # 2 trading days in same ISO week (Mon + Tue)
        cal = ["2024-01-08", "2024-01-09"]
        c1 = _make_contract("SiH4", "2024-03-21", [
            ("2024-01-08", 100.0, 110.0, 10.0),
            ("2024-01-09", 110.0, 115.0, 10.0),
        ])
        front, _ = build_front_schedule_h13b([c1], cal, min_start="2024-01-01")
        # Override execution price on 2024-01-08 from OPEN=100 to 10:10 MSK=105
        # Use mix_bh (100% notional = 1,000,000) under asset key "MIX"
        sim = simulate_ensemble(
            calendar=cal,
            rf_daily=[0.0, 0.001],  # 10 bps daily RF on day 2
            series_fronts={"MIX": front},
            series_signals={"MIX": ([None, None], [None, None])},
            start_idx=0,
            end_idx=1,
            cost_bps=0.0,
            strategy_mode="mix_bh",
            initial_capital=1_000_000.0,
            collateral_eff=0.85,
            exec_price_overrides={("SiH4", "2024-01-08"): 105.0},
        )
        # Day 0: buy notional 1,000,000 at 105*10=1050 => qty = 1_000_000 / 1050
        # Intraday VM = qty * (110 - 105) * 10 = 1_000_000 * (5/105) = 47,619.0476...
        eq0 = 1_000_000.0 * (1.0 + 5.0 / 105.0)
        self.assertAlmostEqual(sim["equities"][0], eq0, places=4)
        # Day 1: gross_prev = qty * 110 * 10 = 1_000_000 * (110/105)
        # free_cash = eq0 - 0.20 * gross_prev; rf_inc = free_cash * 0.85 * 0.001
        gross_prev = 1_000_000.0 * (110.0 / 105.0)
        rf_inc = (eq0 - 0.20 * gross_prev) * 0.85 * 0.001
        vm1 = (1_000_000.0 / 1050.0) * (115.0 - 110.0) * 10.0
        self.assertAlmostEqual(sim["equities"][1], eq0 + rf_inc + vm1, places=4)
        self.assertEqual(sim["metrics"]["execOverrideHits"], 1)

    def test_rf_annual_tax_with_loss_carryforward(self) -> None:
        # Year 2014: -10% (-1M), Year 2015: +20% (+1.8M -> taxable = 1.8M - 1M = 0.8M -> tax = 104,000)
        dates = ["2014-01-06", "2014-12-30", "2015-01-05", "2015-12-30"]
        rets = [0.0, -0.10, 0.0, 0.20]
        res = apply_rf_annual_tax(dates, rets, initial_capital=10_000_000.0, tax_rate=0.13)
        self.assertEqual(res["yearlyTaxesRub"]["2014"], 0.0)
        self.assertAlmostEqual(res["yearlyTaxesRub"]["2015"], 104_000.0, places=2)
        self.assertAlmostEqual(res["afterTaxFinalEquityRub"], 10_800_000.0 - 104_000.0, places=2)

    def test_randomize_conviction_blocks_preserves_length_and_amplitudes(self) -> None:
        seq = [1.0, 1.0, 0.5, 0.0, 0.0, -0.5, -1.0, -1.0, -1.0]
        out = randomize_conviction_blocks({"BR": seq}, seed=42)["BR"]
        self.assertEqual(len(out), len(seq))
        self.assertEqual(sorted(abs(x) for x in out), sorted(abs(x) for x in seq))


if __name__ == "__main__":
    unittest.main()
