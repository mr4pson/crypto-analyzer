"""Unit tests for H14 MOEX 3-asset tactical rotation simulator."""

from __future__ import annotations

import unittest

from h14 import (
    ALL_SLOTS,
    apply_halt_constraints,
    compute_monthly_target_weights,
    randomize_monthly_weights,
    simulate_h14,
)


class TestH14(unittest.TestCase):
    def test_allocation_modes_and_absolute_momentum_filter(self) -> None:
        # 64 days: index 0..63 (lb=3m = 63 days)
        # Cash grows +5%, MCFTRR +20%, RGBITR +10%, GLDRUB_TOM +2% (below cash -> fails filter!)
        n = 64
        cash = [1.0] * n
        cash[-1] = 1.05
        ffill = {
            "MCFTRR": [100.0] * n,
            "RGBITR": [100.0] * n,
            "GLDRUB_TOM": [100.0] * n,
        }
        ffill["MCFTRR"][-1] = 120.0
        ffill["RGBITR"][-1] = 110.0
        ffill["GLDRUB_TOM"][-1] = 102.0

        w_eq = compute_monthly_target_weights(63, ffill, cash, "equal_pass", 3)
        self.assertAlmostEqual(w_eq["MCFTRR"], 1.0 / 3.0)
        self.assertAlmostEqual(w_eq["RGBITR"], 1.0 / 3.0)
        self.assertAlmostEqual(w_eq["GLDRUB_TOM"], 0.0)
        self.assertAlmostEqual(w_eq["CASH"], 1.0 / 3.0)

        w_t2 = compute_monthly_target_weights(63, ffill, cash, "top2", 3)
        self.assertAlmostEqual(w_t2["MCFTRR"], 0.5)
        self.assertAlmostEqual(w_t2["RGBITR"], 0.5)
        self.assertAlmostEqual(w_t2["CASH"], 0.0)

        w_t1 = compute_monthly_target_weights(63, ffill, cash, "top1", 3)
        self.assertAlmostEqual(w_t1["MCFTRR"], 1.0)
        self.assertAlmostEqual(w_t1["CASH"], 0.0)

    def test_halt_freezes_held_asset_and_blocks_buying_halted_asset(self) -> None:
        # Holding 400k MCFTRR + 600k CASH. Target wants 0% MCFTRR, 50% RGBITR, 50% CASH.
        # Both MCFTRR and RGBITR are HALTED today!
        cur = {"MCFTRR": 400_000.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 600_000.0}
        tgt = {"MCFTRR": 0.0, "RGBITR": 0.5, "GLDRUB_TOM": 0.0, "CASH": 0.5}
        trad = {"MCFTRR": False, "RGBITR": False, "GLDRUB_TOM": True}
        new_v = apply_halt_constraints(cur, tgt, trad)
        # MCFTRR must stay frozen at 400k; halted RGBITR cannot be bought -> remaining 600k stays in CASH
        self.assertAlmostEqual(new_v["MCFTRR"], 400_000.0)
        self.assertAlmostEqual(new_v["RGBITR"], 0.0)
        self.assertAlmostEqual(new_v["CASH"], 600_000.0)

    def test_one_day_lag_and_reopen_crash_absorption(self) -> None:
        # Month 1 (Jan): hold 100% MCFTRR from day 0 (Jan 04, px=100).
        # Day 1 (Jan 31): MCFTRR=100.
        # Day 2 (Feb 01, new month rebalance): MCFTRR is HALTED (None)! Signal wants 100% CASH,
        #   but MCFTRR MUST stay frozen!
        # Day 3 (Feb 02): MCFTRR reopens at 70 (-30% crash!). Portfolio absorbs full -30%!
        cal = ["2022-01-04", "2022-01-31", "2022-02-01", "2022-02-02"]
        ds = {
            "calendar": cal,
            "rfDaily": [0.0, 0.0, 0.0, 0.0],
            "cashIndex": [1.0, 1.0, 1.0, 1.0],
            "rawCloses": {
                "MCFTRR": [100.0, 100.0, None, 70.0],
                "RGBITR": [100.0, 100.0, 100.0, 100.0],
                "GLDRUB_TOM": [100.0, 100.0, 100.0, 100.0],
            },
            "ffillCloses": {
                "MCFTRR": [100.0, 100.0, 100.0, 70.0],
                "RGBITR": [100.0, 100.0, 100.0, 100.0],
                "GLDRUB_TOM": [100.0, 100.0, 100.0, 100.0],
            },
        }
        overrides = [
            {"MCFTRR": 1.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 0.0},  # Jan: enter MCFTRR
            {"MCFTRR": 0.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 1.0},  # Feb 01: try to exit while halted!
        ]
        sim = simulate_h14(ds, 0, 3, cost_bps=0.0, strategy_kind="rotation", initial_capital=1_000_000.0, weight_overrides=overrides)
        self.assertEqual(sim["metrics"]["haltFreezes"], 1)
        self.assertAlmostEqual(sim["equities"][-1], 700_000.0, places=2)

    def test_two_sided_switch_cost(self) -> None:
        # 2 months: Month 1 enter 100% MCFTRR from 100% CASH at 20 bps/side => turnover = 2M => cost = 4,000 RUB
        cal = ["2021-01-04", "2021-01-05"]
        ds = {
            "calendar": cal,
            "rfDaily": [0.0, 0.0],
            "cashIndex": [1.0, 1.0],
            "rawCloses": {
                "MCFTRR": [100.0, 100.0],
                "RGBITR": [100.0, 100.0],
                "GLDRUB_TOM": [100.0, 100.0],
            },
            "ffillCloses": {
                "MCFTRR": [100.0, 100.0],
                "RGBITR": [100.0, 100.0],
                "GLDRUB_TOM": [100.0, 100.0],
            },
        }
        ov = [{"MCFTRR": 1.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 0.0}]
        sim = simulate_h14(ds, 0, 1, cost_bps=20.0, strategy_kind="rotation", initial_capital=1_000_000.0, weight_overrides=ov)
        self.assertAlmostEqual(sim["equities"][0], 996_000.0, places=2)
        self.assertAlmostEqual(sim["metrics"]["totalCostsRub"], 4_000.0, places=2)

    def test_randomize_monthly_weights_preserves_cash_and_length(self) -> None:
        mw = [
            {"MCFTRR": 0.5, "RGBITR": 0.5, "GLDRUB_TOM": 0.0, "CASH": 0.0},
            {"MCFTRR": 0.5, "RGBITR": 0.5, "GLDRUB_TOM": 0.0, "CASH": 0.0},
            {"MCFTRR": 0.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 1.0},
            {"MCFTRR": 0.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.5, "CASH": 0.5},
        ]
        out = randomize_monthly_weights(mw, seed=11)
        self.assertEqual(len(out), len(mw))
        self.assertEqual(sorted(w["CASH"] for w in out), sorted(w["CASH"] for w in mw))
        for w in out:
            self.assertAlmostEqual(sum(w[s] for s in ALL_SLOTS), 1.0, places=9)


if __name__ == "__main__":
    unittest.main()
