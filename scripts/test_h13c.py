"""Unit tests for H13c MOEX perpetual funding/basis carry simulator."""

from __future__ import annotations

import unittest

from h13c import (
    PAIR_SPECS,
    TROY_OZ_GRAMS,
    compute_pair_edge,
    pair_margin_req,
    randomize_spread_blocks,
    simulate_carry_spreads,
    simulate_spot_cash_and_carry,
)


def _perp_row(dt: str, secid: str, o: float, c: float, mult: float, swap: float) -> dict:
    return {
        "TRADEDATE": dt,
        "SECID": secid,
        "OPEN": o,
        "HIGH": max(o, c),
        "LOW": min(o, c),
        "CLOSE": c,
        "SETTLEPRICE": c,
        "VALUE": 1000.0 * c * mult,
        "VOLUME": 1000.0,
        "OPENPOSITION": 1000.0,
        "OPENPOSITIONVALUE": 1000.0 * c * mult,
        "WAPRICE": c,
        "SWAPRATE": swap,
    }


def _q_contract(secid: str, lsttrade: str, rows: list[tuple[str, float, float, float]]) -> dict:
    by_date = {}
    for dt, o, c, m in rows:
        by_date[dt] = {
            "TRADEDATE": dt,
            "SECID": secid,
            "OPEN": o,
            "HIGH": max(o, c),
            "LOW": min(o, c),
            "CLOSE": c,
            "SETTLEPRICE": c,
            "VALUE": 1000.0 * c * m,
            "VOLUME": 1000.0,
            "OPENPOSITION": 1000.0,
            "OPENPOSITIONVALUE": 1000.0 * c * m,
            "WAPRICE": c,
        }
    return {"secid": secid, "lsttrade": lsttrade, "by_date": by_date}


class TestH13c(unittest.TestCase):
    def test_short_perp_receives_positive_swaprate_and_pays_imoexdiv(self) -> None:
        # 2 trading days in same ISO week (Mon + Tue)
        cal = ["2024-07-08", "2024-07-09"]
        # IMOEXF drops from 3000 to 2950 at OPEN on day 2 (50 pt ex-div drop); IMOEXDIV = 50 on day 2!
        # SWAPRATE = 1.0 pt/day on both days. MIX flat at 2950 (m=100).
        perps = {
            "USDRUBF": {},
            "CNYRUBF": {},
            "GLDRUBF": {},
            "IMOEXF": {
                "2024-07-08": _perp_row("2024-07-08", "IMOEXF", 3000.0, 3000.0, 10.0, 1.0),
                "2024-07-09": _perp_row("2024-07-09", "IMOEXF", 2950.0, 2950.0, 10.0, 1.0),
            },
        }
        c_mix = _q_contract("MXU4", "2024-09-19", [
            ("2024-07-08", 2950.0, 2950.0, 100.0),
            ("2024-07-09", 2950.0, 2950.0, 100.0),
        ])
        fronts = {
            "Si": [None, None],
            "CNY": [None, None],
            "GOLD": [None, None],
            "MIX": [c_mix, c_mix],
        }
        # Static Short Perp + Long MIX, 0 costs, 0 RF, capital = 1,000,000 (only MOEX_SPREAD available -> N_pair = 1,000,000)
        sim = simulate_carry_spreads(
            cal, [0.0, 0.0], [0.0, 0.0], perps, fronts,
            imoexdiv_by_date={"2024-07-09": 50.0},
            start_idx=0, end_idx=1, cost_bps=0.0, mode="static_short_perp",
            spread_lev=1.0, initial_capital=1_000_000.0,
        )
        # qty_perp = -1_000_000 / (3000 * 10) = -33.333333...
        # Day 0: price unchanged, receives SWAPRATE = -q * 1.0 * 10 = +333.3333 RUB
        # Day 1: price drops -50 (+16,666.67 for short), pays IMOEXDIV 50 (-16,666.67 for short) -> exact 0 div PnL!
        #        plus receives SWAPRATE = +333.3333 RUB. Total PnL = +666.6667 RUB!
        self.assertAlmostEqual(sim["equities"][-1], 1_000_000.0 + 2.0 * (1_000_000.0 / 3000.0), places=4)
        self.assertAlmostEqual(sim["metrics"]["totalDivPnlRub"], -(1_000_000.0 * 50.0 / 3000.0), places=2)

    def test_gold_3leg_triangle_is_neutral_to_usdrub_shock(self) -> None:
        # Gold in USD stays flat at 2500 USD/oz; USD/RUB jumps +20% from 80 to 96 on Day 2!
        # GLDRUBF (RUB/g) jumps +20% from (2500*80/31.1034768) to (2500*96/31.1034768).
        # GOLD (USD/oz) VM = 0 (USD price unchanged).
        # Si (RUB/1000 USD) jumps +20% from 80,000 to 96,000!
        # Short 1M GLDRUBF (-200k) + Long 1M GOLD (0) + Long 1M Si (+200k) => EXACT ZERO PnL!
        cal = ["2024-07-08", "2024-07-09"]
        g1 = 2500.0 * 80.0 / TROY_OZ_GRAMS
        g2 = 2500.0 * 96.0 / TROY_OZ_GRAMS
        perps = {
            "USDRUBF": {},
            "CNYRUBF": {},
            "IMOEXF": {},
            "GLDRUBF": {
                "2024-07-08": _perp_row("2024-07-08", "GLDRUBF", g1, g1, 1.0, 0.0),
                "2024-07-09": _perp_row("2024-07-09", "GLDRUBF", g2, g2, 1.0, 0.0),
            },
        }
        c_gd = _q_contract("GDU4", "2024-09-19", [
            ("2024-07-08", 2500.0, 2500.0, 80.0),
            ("2024-07-09", 2500.0, 2500.0, 96.0),
        ])
        c_si = _q_contract("SiU4", "2024-09-19", [
            ("2024-07-08", 80000.0, 80000.0, 1.0),
            ("2024-07-09", 96000.0, 96000.0, 1.0),
        ])
        fronts = {
            "Si": [c_si, c_si],
            "CNY": [None, None],
            "GOLD": [c_gd, c_gd],
            "MIX": [None, None],
        }
        sim = simulate_carry_spreads(
            cal, [0.0, 0.0], [0.0, 0.0], perps, fronts, {},
            start_idx=0, end_idx=1, cost_bps=0.0, mode="static_short_perp",
            spread_lev=1.0, initial_capital=1_000_000.0,
        )
        self.assertAlmostEqual(sim["equities"][-1], 1_000_000.0, places=4)

    def test_netted_vs_unnetted_margin(self) -> None:
        pos_3leg = {
            "perp": {"qty": -100.0, "last_close": 10000.0, "last_mult": 1.0},  # 1M RUB
            "hedges": {
                "GOLD": {"qty": 4.0, "last_close": 2500.0, "last_mult": 100.0},  # 1M RUB
                "Si": {"qty": 10.0, "last_close": 100000.0, "last_mult": 1.0},  # 1M RUB
            },
        }
        self.assertAlmostEqual(pair_margin_req(pos_3leg, "netted"), 200_000.0, places=2)
        self.assertAlmostEqual(pair_margin_req(pos_3leg, "unnetted"), 600_000.0, places=2)

    def test_dte_lt_7_triggers_hold_flag(self) -> None:
        cal = ["2024-09-10", "2024-09-15"]
        perps = {
            "USDRUBF": {
                "2024-09-10": _perp_row("2024-09-10", "USDRUBF", 90.0, 90.0, 1000.0, 0.05),
                "2024-09-15": _perp_row("2024-09-15", "USDRUBF", 90.0, 90.0, 1000.0, 0.05),
            },
            "CNYRUBF": {},
            "GLDRUBF": {},
            "IMOEXF": {},
        }
        c_si = _q_contract("SiU4", "2024-09-19", [
            ("2024-09-10", 90500.0, 90500.0, 1.0),
            ("2024-09-15", 90100.0, 90100.0, 1.0),
        ])
        fronts = {"Si": [c_si, c_si], "CNY": [None, None], "GOLD": [None, None], "MIX": [None, None]}
        # On 2024-09-10, dte = 9 >= 7 -> hold=False
        e0 = compute_pair_edge("USD_SPREAD", 0, cal, [18.0, 18.0], perps, fronts, w_window=1)
        self.assertIsNotNone(e0)
        assert e0 is not None
        self.assertFalse(e0["hold"])
        # On 2024-09-15, dte = 4 < 7 -> hold=True
        e1 = compute_pair_edge("USD_SPREAD", 1, cal, [18.0, 18.0], perps, fronts, w_window=1)
        self.assertIsNotNone(e1)
        assert e1 is not None
        self.assertTrue(e1["hold"])

    def test_spot_cash_and_carry_notional_and_swap(self) -> None:
        cal = ["2024-07-08", "2024-07-09"]
        spot = {
            "2024-07-08": {"OPEN": 100.0, "CLOSE": 100.0},
            "2024-07-09": {"OPEN": 110.0, "CLOSE": 110.0},
        }
        perp = {
            "2024-07-08": _perp_row("2024-07-08", "GLDRUBF", 100.0, 100.0, 1.0, 0.1),
            "2024-07-09": _perp_row("2024-07-09", "GLDRUBF", 110.0, 110.0, 1.0, 0.1),
        }
        res = simulate_spot_cash_and_carry(cal, [0.0, 0.0], spot, perp, 0, 1, cost_bps=0.0, initial_capital=1_200_000.0)
        # Target notional = 1_200_000 / 1.2 = 1_000_000 (qty = 10,000).
        # Spot +100k, Short Perp -100k -> price cancels. Swap = +10,000 * 0.1 * 2 days = +2,000 RUB!
        self.assertAlmostEqual(res["finalEquityRub"], 1_202_000.0, places=2)

    def test_randomize_spread_blocks_preserves_length_and_zeros(self) -> None:
        seq = [1, 1, 0, 0, 0, -1, -1, 1]
        out = randomize_spread_blocks({"USD_SPREAD": seq}, seed=7)["USD_SPREAD"]
        self.assertEqual(len(out), len(seq))
        self.assertEqual(out.count(0), seq.count(0))


if __name__ == "__main__":
    unittest.main()
