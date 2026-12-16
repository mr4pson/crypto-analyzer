"""H13c: MOEX FORTS perpetual futures funding (`SWAPRATE`) & basis carry vs quarterly
futures and MOEX spot (`GLDRUB_TOM`, `CNYRUB_TOM`).

Implements the preregistered protocol in `docs/research/h13c-protocol.md`:
- Part 1: Mechanism & carry decomposition audit (`SWAPRATE` vs `RUSFAR` vs implied quarterly basis),
  static `Short Perp + Long Q`, static `Long Perp + Short Q`, and static `Long Spot + Short Perp`.
- Part 2: Adaptive carry-spread strategy across 4 delta-neutral FORTS spreads:
  - `USD_SPREAD`: `USDRUBF` vs `Si`
  - `CNY_SPREAD`: `CNYRUBF` vs `CNY`
  - `GLD_SPREAD`: `GLDRUBF` vs (`GOLD` + `Si`) 3-leg FX+gold delta-neutral triangle
  - `MOEX_SPREAD`: `IMOEXF` vs `MIX` (with exact MOEX `IMOEXDIV` dividend adjustment)
- Parameter selection strictly on dev (`2023-01-03..2024-06-30`), one-shot holdout
  (`2024-07-01..2026-11-30`), both netted (20%) and unnetted (40%/60%) margin models,
  10:10 MSK main-session execution audit, 85% collateral drag, and 13% annual RF NDFL tax.
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from datetime import date
from pathlib import Path
from typing import Any

from h13 import (
    build_forts_calendar,
    build_front_schedule,
    is_finite_num,
    is_pos_finite,
    is_valid_bar,
    percentile,
    row_to_dict,
)
from h13_data import DATED_SERIES as H13_DATED_SERIES, PERPETUALS
from h13a import (
    BASE_COST_BPS,
    BOOTSTRAP_REPEATS,
    INITIAL_CAPITAL_RUB,
    MARGIN_RATE,
    RANDOM_RUNS,
    STRESS_COST_BPS,
    block_bootstrap_ci,
    build_rusfar_series,
    compute_performance_metrics,
    compute_rf_daily_returns,
    is_new_week,
    row_multiplier,
)
from h13b import apply_rf_annual_tax, compute_yearly_breakdown
from h13c_data import DEV_START, END_DATE, HOLDOUT_START

TROY_OZ_GRAMS = 31.1034768
W_GRID = [5, 10, 20]
TAU_GRID = [2.0, 4.0, 6.0]
BOOTSTRAP_SEED_H13C = 20261218
MIN_DTE_FOR_BASIS = 7

PAIR_SPECS: dict[str, dict[str, Any]] = {
    "USD_SPREAD": {"perp": "USDRUBF", "hedges": ["Si"], "has_div": False},
    "CNY_SPREAD": {"perp": "CNYRUBF", "hedges": ["CNY"], "has_div": False},
    "GLD_SPREAD": {"perp": "GLDRUBF", "hedges": ["GOLD", "Si"], "has_div": False},
    "MOEX_SPREAD": {"perp": "IMOEXF", "hedges": ["MIX"], "has_div": True},
}


def build_perp_by_date(perps_raw: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for sec in PERPETUALS:
        cols = perps_raw[sec]["columns"]
        by_dt: dict[str, dict[str, Any]] = {}
        for raw in perps_raw[sec]["data"]:
            rd = row_to_dict(cols, raw)
            dt = rd.get("TRADEDATE")
            if dt:
                by_dt[str(dt)] = rd
        out[sec] = by_dt
    return out


def build_extra_by_date(extra_raw: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for name, block in extra_raw.items():
        cols = block["columns"]
        by_dt: dict[str, dict[str, Any]] = {}
        for raw in block["data"]:
            rd = row_to_dict(cols, raw)
            dt = rd.get("TRADEDATE")
            if dt:
                by_dt[str(dt)] = rd
        out[name] = by_dt
    return out


def is_valid_perp_bar(row: dict[str, Any] | None) -> bool:
    return is_valid_bar(row) and row is not None and is_finite_num(row.get("SWAPRATE"))


def compute_pair_edge(
    pair_name: str,
    as_of_idx: int,
    calendar: list[str],
    rusfar_pct: list[float],
    perp_by_date: dict[str, dict[str, dict[str, Any]]],
    fronts: dict[str, list[dict[str, Any] | None]],
    w_window: int,
) -> dict[str, Any] | None:
    """Compute `(funding_ann_pct, basis_ann_pct, edge_pct)` strictly using data `<= as_of_idx`.

    Returns `None` if history `< w_window` or missing bars; returns `hold=True` if `dte < MIN_DTE_FOR_BASIS`.
    """
    if as_of_idx < 0:
        return None
    spec = PAIR_SPECS[pair_name]
    perp_sec = spec["perp"]
    p_map = perp_by_date[perp_sec]

    # Trailing W-day realized funding rate (annualized % = mean(SWAPRATE / SETTLEPRICE) * 252 * 100)
    rates: list[float] = []
    k = as_of_idx
    while k >= 0 and len(rates) < w_window:
        r = p_map.get(calendar[k])
        if is_valid_perp_bar(r):
            assert r is not None
            rates.append(float(r["SWAPRATE"]) / float(r["SETTLEPRICE"]))
        k -= 1
    if len(rates) < w_window:
        return None
    f_ann = statistics.mean(rates) * 252.0 * 100.0

    dt = calendar[as_of_idx]
    p_row = p_map.get(dt)
    if not is_valid_perp_bar(p_row):
        return None
    assert p_row is not None
    p_close = float(p_row["CLOSE"])
    p_mult = row_multiplier(p_row)
    p_notional = p_close * p_mult

    if pair_name == "MOEX_SPREAD":
        # Dividend-adjusted fair carry identity: (SWAPRATE - div) - (RUSFAR - div) = SWAPRATE - RUSFAR
        b_ann = rusfar_pct[as_of_idx]
        return {"fAnn": f_ann, "bAnn": b_ann, "edge": f_ann - b_ann, "hold": False}

    if pair_name in ("USD_SPREAD", "CNY_SPREAD"):
        q_ac = spec["hedges"][0]
        c_q = fronts[q_ac][as_of_idx]
        q_row = c_q["by_date"].get(dt) if c_q is not None else None
        if c_q is None or not is_valid_bar(q_row):
            return None
        assert q_row is not None
        dte = (date.fromisoformat(c_q["lsttrade"]) - date.fromisoformat(dt)).days
        if dte < MIN_DTE_FOR_BASIS:
            return {"fAnn": f_ann, "bAnn": None, "edge": None, "hold": True}
        q_notional = float(q_row["CLOSE"]) * row_multiplier(q_row)
        b_ann = (q_notional / p_notional - 1.0) * (365.0 / dte) * 100.0
        return {"fAnn": f_ann, "bAnn": b_ann, "edge": f_ann - b_ann, "hold": False}

    if pair_name == "GLD_SPREAD":
        c_gd = fronts["GOLD"][as_of_idx]
        c_si = fronts["Si"][as_of_idx]
        gd_row = c_gd["by_date"].get(dt) if c_gd is not None else None
        si_row = c_si["by_date"].get(dt) if c_si is not None else None
        usd_row = perp_by_date["USDRUBF"].get(dt)
        if c_gd is None or c_si is None or not is_valid_bar(gd_row) or not is_valid_bar(si_row) or not is_valid_perp_bar(usd_row):
            return None
        assert gd_row is not None and si_row is not None and usd_row is not None
        dte_gd = (date.fromisoformat(c_gd["lsttrade"]) - date.fromisoformat(dt)).days
        dte_si = (date.fromisoformat(c_si["lsttrade"]) - date.fromisoformat(dt)).days
        if min(dte_gd, dte_si) < MIN_DTE_FOR_BASIS:
            return {"fAnn": f_ann, "bAnn": None, "edge": None, "hold": True}
        gd_notional = float(gd_row["CLOSE"]) * row_multiplier(gd_row)
        si_notional = float(si_row["CLOSE"]) * row_multiplier(si_row)
        usd_notional = float(usd_row["CLOSE"]) * row_multiplier(usd_row)
        # Forward RUB gold per gram replicated by GOLD (USD/oz) + Si (USD/RUB forward)
        synth_gld_rub_per_g = (gd_notional / TROY_OZ_GRAMS) * (si_notional / usd_notional)
        b_ann = (synth_gld_rub_per_g / p_close - 1.0) * (365.0 / dte_gd) * 100.0
        return {"fAnn": f_ann, "bAnn": b_ann, "edge": f_ann - b_ann, "hold": False}

    raise ValueError(f"Unknown pair: {pair_name}")


def audit_funding_mechanism(
    calendar: list[str],
    rusfar_pct: list[float],
    perp_by_date: dict[str, dict[str, dict[str, Any]]],
    fronts: dict[str, list[dict[str, Any] | None]],
    imoexdiv_by_date: dict[str, float],
    start_idx: int,
    end_idx: int,
) -> dict[str, Any]:
    """Summarize daily SWAPRATE distribution vs RUSFAR and implied basis on `[start_idx, end_idx]`."""
    out: dict[str, Any] = {}
    mean_rusfar = statistics.mean(rusfar_pct[start_idx : end_idx + 1])
    for pair_name, spec in PAIR_SPECS.items():
        p_sec = spec["perp"]
        p_map = perp_by_date[p_sec]
        ann_swaps: list[float] = []
        bases: list[float] = []
        pos_days = neg_days = zero_days = 0
        div_yield_sum = 0.0
        div_days = 0
        for i in range(start_idx, end_idx + 1):
            dt = calendar[i]
            r = p_map.get(dt)
            if not is_valid_perp_bar(r):
                continue
            assert r is not None
            sr = float(r["SWAPRATE"])
            sp = float(r["SETTLEPRICE"])
            ann_swaps.append((sr / sp) * 252.0 * 100.0)
            if sr > 0:
                pos_days += 1
            elif sr < 0:
                neg_days += 1
            else:
                zero_days += 1
            if spec["has_div"]:
                dv = imoexdiv_by_date.get(dt, 0.0)
                if dv > 0:
                    div_yield_sum += (dv / sp) * 100.0
                    div_days += 1
            edge_info = compute_pair_edge(pair_name, i, calendar, rusfar_pct, perp_by_date, fronts, 1)
            if edge_info and not edge_info["hold"] and edge_info["bAnn"] is not None:
                bases.append(edge_info["bAnn"])
        n = len(ann_swaps)
        out[pair_name] = {
            "perp": p_sec,
            "days": n,
            "meanRusfarPct": round(mean_rusfar, 2),
            "meanSwapAnnPct": round(statistics.mean(ann_swaps), 2) if ann_swaps else None,
            "medianSwapAnnPct": round(statistics.median(ann_swaps), 2) if ann_swaps else None,
            "p10SwapAnnPct": round(percentile(ann_swaps, 0.10) or 0.0, 2) if ann_swaps else None,
            "p90SwapAnnPct": round(percentile(ann_swaps, 0.90) or 0.0, 2) if ann_swaps else None,
            "pctDaysPositiveSwap": round(100.0 * pos_days / max(1, n), 1),
            "pctDaysNegativeSwap": round(100.0 * neg_days / max(1, n), 1),
            "pctDaysZeroSwap": round(100.0 * zero_days / max(1, n), 1),
            "meanImpliedBasisAnnPct": round(statistics.mean(bases), 2) if bases else None,
            "medianImpliedBasisAnnPct": round(statistics.median(bases), 2) if bases else None,
            "imoexDivEvents": div_days if spec["has_div"] else 0,
            "imoexDivTotalPct": round(div_yield_sum, 2) if spec["has_div"] else 0.0,
        }
    return out


def pair_margin_req(pair_pos: dict[str, Any], margin_mode: str) -> float:
    """Compute ruble margin requirement for one pair's open sub-positions."""
    perp_pos = pair_pos.get("perp")
    hedges = pair_pos.get("hedges", {})
    abs_perp = abs(perp_pos["qty"]) * perp_pos["last_close"] * perp_pos["last_mult"] if perp_pos else 0.0
    abs_hedges = [abs(h["qty"]) * h["last_close"] * h["last_mult"] for h in hedges.values()]
    if margin_mode == "netted":
        # 20% of one-leg spread notional (conservative NCC calendar-spread netting)
        one_leg = max([abs_perp] + abs_hedges) if (abs_perp > 0 or abs_hedges) else 0.0
        return MARGIN_RATE * one_leg
    if margin_mode == "unnetted":
        # 20% on every leg separately (40% on 2-leg, 60% on 3-leg)
        return MARGIN_RATE * (abs_perp + sum(abs_hedges))
    raise ValueError(f"Unknown margin_mode: {margin_mode}")


def pair_gross_notional(pair_pos: dict[str, Any]) -> float:
    perp_pos = pair_pos.get("perp")
    hedges = pair_pos.get("hedges", {})
    abs_perp = abs(perp_pos["qty"]) * perp_pos["last_close"] * perp_pos["last_mult"] if perp_pos else 0.0
    return abs_perp + sum(abs(h["qty"]) * h["last_close"] * h["last_mult"] for h in hedges.values())


def simulate_carry_spreads(
    calendar: list[str],
    rusfar_pct: list[float],
    rf_daily: list[float],
    perp_by_date: dict[str, dict[str, dict[str, Any]]],
    fronts: dict[str, list[dict[str, Any] | None]],
    imoexdiv_by_date: dict[str, float],
    start_idx: int,
    end_idx: int,
    cost_bps: float,
    mode: str,
    w_window: int = 10,
    tau_pct: float = 4.0,
    spread_lev: float = 1.0,
    margin_mode: str = "netted",
    initial_capital: float = INITIAL_CAPITAL_RUB,
    integer_contracts: bool = False,
    collateral_eff: float = 1.0,
    exec_price_overrides: dict[tuple[str, str], float] | None = None,
    direction_overrides: dict[str, list[int]] | None = None,
) -> dict[str, Any]:
    """Run exact MOEX FORTS mark-to-market simulation for perpetual-vs-quarterly carry spreads.

    `mode`:
      - `"adaptive"`: dynamic `edge = F_ann - B_ann` vs `±tau_pct`
      - `"static_short_perp"`: always `dir = +1` (Short Perp + Long Hedge)
      - `"static_long_perp"`: always `dir = -1` (Long Perp + Short Hedge)
      - `"rf_only"`: 100% RUSFAR cash
    """
    cost_rate = cost_bps / 10_000.0
    equity = float(initial_capital)
    # positions[pair_name] = {"dir": int, "perp": {...}|None, "hedges": {ac: {...}}}
    positions: dict[str, dict[str, Any]] = {
        p: {"dir": 0, "perp": None, "hedges": {}} for p in PAIR_SPECS
    }

    dates_out: list[str] = []
    equities: list[float] = []
    daily_returns: list[float] = []
    rf_returns: list[float] = []
    gross_leverages: list[float] = []
    min_free_margin_pct = 100.0
    margin_breaches = 0

    rebalance_count = 0
    direction_changes = 0
    rollover_trades = 0
    total_turnover_rub = 0.0
    total_costs_rub = 0.0
    total_rf_income_rub = 0.0
    total_swap_pnl_rub = 0.0
    total_div_pnl_rub = 0.0
    pair_pnl: dict[str, float] = {p: 0.0 for p in PAIR_SPECS}
    pair_swap_pnl: dict[str, float] = {p: 0.0 for p in PAIR_SPECS}
    pair_div_pnl: dict[str, float] = {p: 0.0 for p in PAIR_SPECS}
    pair_costs: dict[str, float] = {p: 0.0 for p in PAIR_SPECS}
    weekly_dirs: dict[str, list[int]] = {p: [] for p in PAIR_SPECS}
    exec_override_hits = 0
    exec_override_misses = 0

    week_idx = -1

    def pair_tradable_today(pair_name: str, idx: int) -> bool:
        dt_loc = calendar[idx]
        spec = PAIR_SPECS[pair_name]
        if not is_valid_perp_bar(perp_by_date[spec["perp"]].get(dt_loc)):
            return False
        for h_ac in spec["hedges"]:
            c_h = fronts[h_ac][idx]
            if c_h is None or not is_valid_bar(c_h["by_date"].get(dt_loc)):
                return False
        return True

    def get_exec(secid: str, dt_loc: str, open_px: float) -> float:
        nonlocal exec_override_hits, exec_override_misses
        if exec_price_overrides is not None:
            ov = exec_price_overrides.get((secid, dt_loc))
            if ov is not None and is_pos_finite(ov):
                exec_override_hits += 1
                return float(ov)
            exec_override_misses += 1
        return open_px

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity

        # 1. RUSFAR accrual on free cash from t-1 -> t
        if t > start_idx:
            margin_prev = sum(pair_margin_req(pp, margin_mode) for pp in positions.values())
            free_cash = max(0.0, eq_prev - margin_prev)
            rf_inc = free_cash * collateral_eff * rf_daily[t]
            equity += rf_inc
            total_rf_income_rub += rf_inc

        rebal = is_new_week(calendar, t, start_idx)
        target_dirs: dict[str, int] = {}
        target_pair_notionals: dict[str, float] = {}

        if rebal:
            rebalance_count += 1
            week_idx += 1
            avail_pairs = [p for p in PAIR_SPECS if pair_tradable_today(p, t)]
            # For adaptive mode, also verify signal readiness before counting pair as eligible
            if mode == "adaptive":
                ready_pairs: list[str] = []
                for p in avail_pairs:
                    prev_dir = positions[p]["dir"]
                    if direction_overrides is not None and p in direction_overrides:
                        d_new = direction_overrides[p][week_idx]
                        ready_pairs.append(p)
                        target_dirs[p] = d_new
                    else:
                        info = compute_pair_edge(p, t - 1, calendar, rusfar_pct, perp_by_date, fronts, w_window)
                        if info is None:
                            continue
                        ready_pairs.append(p)
                        if info["hold"]:
                            target_dirs[p] = prev_dir
                        else:
                            edge = info["edge"]
                            if edge > tau_pct:
                                target_dirs[p] = 1
                            elif edge < -tau_pct:
                                target_dirs[p] = -1
                            else:
                                target_dirs[p] = 0
                k_elig = len(ready_pairs)
                for p in PAIR_SPECS:
                    d_now = target_dirs.get(p, 0)
                    weekly_dirs[p].append(d_now)
                    if k_elig > 0 and d_now != 0:
                        target_pair_notionals[p] = spread_lev * eq_prev / k_elig
                    else:
                        target_pair_notionals[p] = 0.0
            elif mode == "static_short_perp":
                k_elig = len(avail_pairs)
                for p in PAIR_SPECS:
                    d_now = 1 if p in avail_pairs else 0
                    target_dirs[p] = d_now
                    weekly_dirs[p].append(d_now)
                    target_pair_notionals[p] = (spread_lev * eq_prev / k_elig) if (k_elig > 0 and d_now != 0) else 0.0
            elif mode == "static_long_perp":
                k_elig = len(avail_pairs)
                for p in PAIR_SPECS:
                    d_now = -1 if p in avail_pairs else 0
                    target_dirs[p] = d_now
                    weekly_dirs[p].append(d_now)
                    target_pair_notionals[p] = (spread_lev * eq_prev / k_elig) if (k_elig > 0 and d_now != 0) else 0.0
            elif mode == "rf_only":
                for p in PAIR_SPECS:
                    target_dirs[p] = 0
                    weekly_dirs[p].append(0)
                    target_pair_notionals[p] = 0.0
            else:
                raise ValueError(f"Unknown mode: {mode}")

        # 2. Process every pair's perp leg and quarterly hedge leg(s)
        for pair_name, spec in PAIR_SPECS.items():
            p_state = positions[pair_name]
            p_sec = spec["perp"]
            p_row = perp_by_date[p_sec].get(dt)
            if not is_valid_perp_bar(p_row):
                continue
            assert p_row is not None

            if rebal:
                old_dir = p_state["dir"]
                new_dir = target_dirs.get(pair_name, old_dir)
                if new_dir != old_dir:
                    direction_changes += 1
                p_state["dir"] = new_dir
                n_pair = target_pair_notionals.get(pair_name, 0.0)
            else:
                new_dir = p_state["dir"]
                n_pair = 0.0

            # 2a. Perpetual leg
            p_pos = p_state["perp"]
            close_p = float(p_row["CLOSE"])
            mult_p = row_multiplier(p_row)
            swap_p = float(p_row["SWAPRATE"])
            div_p = imoexdiv_by_date.get(dt, 0.0) if spec["has_div"] else 0.0

            if not rebal:
                if p_pos is not None:
                    q = p_pos["qty"]
                    vm_px = q * (close_p - p_pos["last_close"]) * mult_p
                    vm_sw = -q * swap_p * mult_p
                    vm_dv = q * div_p * mult_p
                    net_p = vm_px + vm_sw + vm_dv
                    equity += net_p
                    pair_pnl[pair_name] += net_p
                    pair_swap_pnl[pair_name] += vm_sw
                    pair_div_pnl[pair_name] += vm_dv
                    total_swap_pnl_rub += vm_sw
                    total_div_pnl_rub += vm_dv
                    p_pos["last_close"] = close_p
                    p_pos["last_mult"] = mult_p
            else:
                exec_p = get_exec(p_sec, dt, float(p_row["OPEN"]))
                old_q = p_pos["qty"] if p_pos is not None else 0.0
                # dir = +1 => Short Perp (-n_pair); dir = -1 => Long Perp (+n_pair)
                t_notional_p = (-new_dir) * n_pair
                raw_q = t_notional_p / (exec_p * mult_p) if t_notional_p != 0.0 else 0.0
                new_q = float(round(raw_q)) if integer_contracts else raw_q

                vm_gap = old_q * (exec_p - p_pos["last_close"]) * mult_p if p_pos is not None else 0.0
                vm_dv = old_q * div_p * mult_p if p_pos is not None else 0.0
                vm_intra = new_q * (close_p - exec_p) * mult_p
                vm_sw = -new_q * swap_p * mult_p
                turn = abs((new_q - old_q) * exec_p * mult_p)
                cost = turn * cost_rate
                net_p = vm_gap + vm_dv + vm_intra + vm_sw - cost

                equity += net_p
                pair_pnl[pair_name] += net_p
                pair_swap_pnl[pair_name] += vm_sw
                pair_div_pnl[pair_name] += vm_dv
                pair_costs[pair_name] += cost
                total_swap_pnl_rub += vm_sw
                total_div_pnl_rub += vm_dv
                total_turnover_rub += turn
                total_costs_rub += cost

                if new_q == 0.0:
                    p_state["perp"] = None
                else:
                    p_state["perp"] = {
                        "secid": p_sec,
                        "qty": new_q,
                        "last_close": close_p,
                        "last_mult": mult_p,
                    }

            # 2b. Quarterly hedge leg(s)
            for h_ac in spec["hedges"]:
                h_pos = p_state["hedges"].get(h_ac)
                c_curr = fronts[h_ac][t]
                row_curr = c_curr["by_date"].get(dt) if c_curr is not None else None
                if c_curr is None or not is_valid_bar(row_curr):
                    continue
                assert row_curr is not None
                close_q = float(row_curr["CLOSE"])
                mult_q = row_multiplier(row_curr)
                rolled = h_pos is not None and h_pos["secid"] != c_curr["secid"]

                if not rebal and not rolled:
                    if h_pos is not None:
                        vm = h_pos["qty"] * (close_q - h_pos["last_close"]) * mult_q
                        equity += vm
                        pair_pnl[pair_name] += vm
                        h_pos["last_close"] = close_q
                        h_pos["last_mult"] = mult_q
                    continue

                exec_q = get_exec(c_curr["secid"], dt, float(row_curr["OPEN"]))
                old_q = h_pos["qty"] if h_pos is not None else 0.0
                if h_pos is not None:
                    if rolled:
                        row_old = h_pos["contract"]["by_date"].get(dt)
                        if not is_valid_bar(row_old):
                            raise RuntimeError(f"Missing outgoing rollover bar {h_ac} {h_pos['secid']} on {dt}")
                        assert row_old is not None
                        exec_old = get_exec(h_pos["secid"], dt, float(row_old["OPEN"]))
                        mult_old = row_multiplier(row_old)
                        vm_gap = old_q * (exec_old - h_pos["last_close"]) * mult_old
                        old_notional_exec = old_q * exec_old * mult_old
                    else:
                        vm_gap = old_q * (exec_q - h_pos["last_close"]) * mult_q
                        old_notional_exec = old_q * exec_q * mult_q
                else:
                    vm_gap = 0.0
                    old_notional_exec = 0.0

                if rebal:
                    # dir = +1 => Long Hedge (+n_pair); dir = -1 => Short Hedge (-n_pair)
                    t_notional_q = (+new_dir) * n_pair
                    raw_q = t_notional_q / (exec_q * mult_q) if t_notional_q != 0.0 else 0.0
                else:
                    raw_q = old_notional_exec / (exec_q * mult_q)
                new_q = float(round(raw_q)) if integer_contracts else raw_q

                if rolled:
                    rollover_trades += 1
                    turn = abs(old_notional_exec) + abs(new_q * exec_q * mult_q)
                else:
                    turn = abs((new_q - old_q) * exec_q * mult_q)
                cost = turn * cost_rate
                vm_intra = new_q * (close_q - exec_q) * mult_q
                net_q = vm_gap + vm_intra - cost

                equity += net_q
                pair_pnl[pair_name] += net_q
                pair_costs[pair_name] += cost
                total_turnover_rub += turn
                total_costs_rub += cost

                if new_q == 0.0:
                    p_state["hedges"].pop(h_ac, None)
                else:
                    p_state["hedges"][h_ac] = {
                        "secid": c_curr["secid"],
                        "contract": c_curr,
                        "qty": new_q,
                        "last_close": close_q,
                        "last_mult": mult_q,
                    }

        # 3. End-of-day margin & return stats
        margin_end = sum(pair_margin_req(pp, margin_mode) for pp in positions.values())
        gross_end = sum(pair_gross_notional(pp) for pp in positions.values())
        lev = gross_end / equity if equity > 0 else float("inf")
        free_pct = ((equity - margin_end) / equity * 100.0) if equity > 0 else -100.0
        if free_pct < min_free_margin_pct:
            min_free_margin_pct = free_pct
        if equity <= margin_end:
            margin_breaches += 1

        day_ret = (equity / eq_prev - 1.0) if eq_prev > 0 else 0.0
        dates_out.append(dt)
        equities.append(equity)
        daily_returns.append(day_ret)
        rf_returns.append(0.0 if t == start_idx else rf_daily[t])
        gross_leverages.append(lev)

    metrics = compute_performance_metrics(dates_out, equities, daily_returns, rf_returns, initial_capital)
    metrics.update({
        "rebalanceCount": rebalance_count,
        "directionChanges": direction_changes,
        "rolloverTrades": rollover_trades,
        "totalTurnoverRub": round(total_turnover_rub, 2),
        "totalCostsRub": round(total_costs_rub, 2),
        "totalRfIncomeRub": round(total_rf_income_rub, 2),
        "totalSwapPnlRub": round(total_swap_pnl_rub, 2),
        "totalDivPnlRub": round(total_div_pnl_rub, 2),
        "avgGrossLeverage": round(statistics.mean(gross_leverages), 4) if gross_leverages else 0.0,
        "maxGrossLeverage": round(max(gross_leverages), 4) if gross_leverages else 0.0,
        "minFreeMarginPct": round(min_free_margin_pct, 4),
        "marginBreaches": margin_breaches,
        "pairNetPnlRub": {p: round(v, 2) for p, v in pair_pnl.items()},
        "pairSwapPnlRub": {p: round(v, 2) for p, v in pair_swap_pnl.items()},
        "pairDivPnlRub": {p: round(v, 2) for p, v in pair_div_pnl.items()},
        "pairCostsRub": {p: round(v, 2) for p, v in pair_costs.items()},
        "execOverrideHits": exec_override_hits,
        "execOverrideMisses": exec_override_misses,
    })
    return {
        "metrics": metrics,
        "dates": dates_out,
        "equities": equities,
        "dailyReturns": daily_returns,
        "rfReturns": rf_returns,
        "weeklyDirs": weekly_dirs,
    }


def simulate_spot_cash_and_carry(
    calendar: list[str],
    rf_daily: list[float],
    spot_by_date: dict[str, dict[str, Any]],
    perp_map: dict[str, dict[str, Any]],
    start_idx: int,
    end_idx: int,
    cost_bps: float,
    initial_capital: float = INITIAL_CAPITAL_RUB,
) -> dict[str, Any]:
    """Static Long Spot (100% funded) + Short Perp (20% margin) => 0.8333x notional, 0% free cash."""
    cost_rate = cost_bps / 10_000.0
    equity = float(initial_capital)
    spot_qty = 0.0
    perp_qty = 0.0
    last_spot_close = 0.0
    last_perp_close = 0.0
    last_perp_mult = 1.0

    dates_out: list[str] = []
    equities: list[float] = []
    daily_returns: list[float] = []
    rf_returns: list[float] = []
    total_costs = 0.0
    total_swap = 0.0

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity
        s_row = spot_by_date.get(dt)
        p_row = perp_map.get(dt)
        s_ok = s_row is not None and is_pos_finite(s_row.get("OPEN")) and is_pos_finite(s_row.get("CLOSE"))
        p_ok = is_valid_perp_bar(p_row)

        if s_ok and p_ok:
            assert s_row is not None and p_row is not None
            s_open, s_close = float(s_row["OPEN"]), float(s_row["CLOSE"])
            p_open, p_close = float(p_row["OPEN"]), float(p_row["CLOSE"])
            p_mult = row_multiplier(p_row)
            swap_p = float(p_row["SWAPRATE"])

            rebal = is_new_week(calendar, t, start_idx)
            if rebal:
                target_n = eq_prev / (1.0 + MARGIN_RATE)  # 0.8333x equity
                new_sq = target_n / s_open
                new_pq = -target_n / (p_open * p_mult)

                vm_s_gap = spot_qty * (s_open - last_spot_close) if spot_qty != 0 else 0.0
                vm_p_gap = perp_qty * (p_open - last_perp_close) * p_mult if perp_qty != 0 else 0.0
                vm_s_intra = new_sq * (s_close - s_open)
                vm_p_intra = new_pq * (p_close - p_open) * p_mult
                vm_sw = -new_pq * swap_p * p_mult

                cost = (abs((new_sq - spot_qty) * s_open) + abs((new_pq - perp_qty) * p_open * p_mult)) * cost_rate
                equity += vm_s_gap + vm_p_gap + vm_s_intra + vm_p_intra + vm_sw - cost
                total_costs += cost
                total_swap += vm_sw
                spot_qty, perp_qty = new_sq, new_pq
                last_spot_close, last_perp_close, last_perp_mult = s_close, p_close, p_mult
            else:
                vm_s = spot_qty * (s_close - last_spot_close)
                vm_p = perp_qty * (p_close - last_perp_close) * p_mult
                vm_sw = -perp_qty * swap_p * p_mult
                equity += vm_s + vm_p + vm_sw
                total_swap += vm_sw
                last_spot_close, last_perp_close, last_perp_mult = s_close, p_close, p_mult

        dates_out.append(dt)
        equities.append(equity)
        daily_returns.append((equity / eq_prev - 1.0) if eq_prev > 0 else 0.0)
        rf_returns.append(0.0 if t == start_idx else rf_daily[t])

    m = compute_performance_metrics(dates_out, equities, daily_returns, rf_returns, initial_capital)
    m["totalCostsRub"] = round(total_costs, 2)
    m["totalSwapPnlRub"] = round(total_swap, 2)
    return m


def randomize_spread_blocks(weekly_dirs: dict[str, list[int]], seed: int) -> dict[str, list[int]]:
    """Permute contiguous runs of identical state per pair and randomize non-zero signs `±1`."""
    rng = random.Random(seed)
    out: dict[str, list[int]] = {}
    for p, seq in weekly_dirs.items():
        runs: list[tuple[int, int]] = []
        i = 0
        while i < len(seq):
            j = i + 1
            while j < len(seq) and seq[j] == seq[i]:
                j += 1
            runs.append((0 if seq[i] == 0 else 1, j - i))
            i = j
        rng.shuffle(runs)
        rebuilt: list[int] = []
        for nz, ln in runs:
            if nz == 0:
                rebuilt.extend([0] * ln)
            else:
                s = rng.choice([-1, 1])
                rebuilt.extend([s] * ln)
        out[p] = rebuilt
    return out


def run_h13c(h13_dir: Path, h13b_dir: Path, h13c_dir: Path) -> dict[str, Any]:
    benchmarks = json.loads((h13_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps_raw = json.loads((h13_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13_DATED_SERIES
    }
    extra_raw = json.loads((h13c_dir / "extra_series.json").read_text(encoding="utf-8"))
    extra_by_date = build_extra_by_date(extra_raw)
    imoexdiv_by_date = {
        dt: float(r["CLOSE"])
        for dt, r in extra_by_date["IMOEXDIV"].items()
        if is_finite_num(r.get("CLOSE"))
    }

    # Combine 10:10 MSK execution overrides (quarterly from h13b + perpetuals from h13c)
    overrides_1010: dict[tuple[str, str], float] = {}
    perp_10m_raw = json.loads((h13c_dir / "intraday_perps_holdout_10m.json").read_text(encoding="utf-8"))
    for k, info in perp_10m_raw.items():
        sec, dt = k.split("|", 1)
        if is_pos_finite(info.get("execPrice")):
            overrides_1010[(sec, dt)] = float(info["execPrice"])
    q_10m_path = h13b_dir / "intraday_2024_2026_10m.json"
    if q_10m_path.exists():
        q_10m_raw = json.loads(q_10m_path.read_text(encoding="utf-8"))
        for k, info in q_10m_raw.items():
            sec, dt = k.split("|", 1)
            if is_pos_finite(info.get("execPrice")):
                overrides_1010[(sec, dt)] = float(info["execPrice"])

    calendar = build_forts_calendar(series_data, perps_raw)
    rusfar_pct = build_rusfar_series(benchmarks, calendar)
    rf_daily = compute_rf_daily_returns(calendar, rusfar_pct)
    perp_by_date = build_perp_by_date(perps_raw)
    fronts: dict[str, list[dict[str, Any] | None]] = {}
    for ac in ("Si", "CNY", "GOLD", "MIX"):
        f, _ = build_front_schedule(series_data[ac], calendar)
        fronts[ac] = f

    dev_start_idx = next(i for i, d in enumerate(calendar) if d >= DEV_START)
    holdout_idx = next(i for i, d in enumerate(calendar) if d >= HOLDOUT_START)
    dev_end_idx = holdout_idx - 1
    end_idx = len(calendar) - 1

    # Part 1: Mechanism audit on dev and holdout
    mech_dev = audit_funding_mechanism(calendar, rusfar_pct, perp_by_date, fronts, imoexdiv_by_date, dev_start_idx, dev_end_idx)
    mech_holdout = audit_funding_mechanism(calendar, rusfar_pct, perp_by_date, fronts, imoexdiv_by_date, holdout_idx, end_idx)

    # Static spot cash-and-carry audit on holdout (6 bps stress)
    spot_gld_holdout = simulate_spot_cash_and_carry(
        calendar, rf_daily, extra_by_date["GLDRUB_TOM"], perp_by_date["GLDRUBF"],
        holdout_idx, end_idx, STRESS_COST_BPS,
    )
    spot_cny_holdout = simulate_spot_cash_and_carry(
        calendar, rf_daily, extra_by_date["CNYRUB_TOM"], perp_by_date["CNYRUBF"],
        holdout_idx, end_idx, STRESS_COST_BPS,
    )

    # Part 2: Dev grid search (9 configs, strictly on 2023-01-03..2024-06-30 at 6 bps stress)
    dev_grid: list[dict[str, Any]] = []
    for w in W_GRID:
        for tau in TAU_GRID:
            sim_d = simulate_carry_spreads(
                calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
                dev_start_idx, dev_end_idx, STRESS_COST_BPS, "adaptive",
                w_window=w, tau_pct=tau, spread_lev=1.0, margin_mode="netted",
            )
            dev_grid.append({
                "W": w,
                "tau": tau,
                "totalReturnPct": sim_d["metrics"]["totalReturnPct"],
                "rfTotalReturnPct": sim_d["metrics"]["rfTotalReturnPct"],
                "excessReturnPct": sim_d["metrics"]["excessReturnPct"],
                "excessSharpe": sim_d["metrics"]["excessSharpe"],
                "maxDrawdownPct": sim_d["metrics"]["maxDrawdownPct"],
                "directionChanges": sim_d["metrics"]["directionChanges"],
                "marginBreaches": sim_d["metrics"]["marginBreaches"],
            })
    best_dev = max(dev_grid, key=lambda x: (x["excessSharpe"], x["excessReturnPct"]))
    w_star, tau_star = int(best_dev["W"]), float(best_dev["tau"])

    # One-shot holdout evaluation (`2024-07-01..2026-11-30`)
    cand_base = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, BASE_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
    )
    cand_stress = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
    )
    cand_unnetted = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="unnetted",
    )
    cand_1010 = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
        exec_price_overrides=overrides_1010,
    )

    # Benchmarks on holdout (6 bps stress)
    rf_only = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "rf_only",
    )
    static_short_perp = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "static_short_perp",
        spread_lev=1.0, margin_mode="netted",
    )
    static_long_perp = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "static_long_perp",
        spread_lev=1.0, margin_mode="netted",
    )
    static_short_perp_unnetted = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "static_short_perp",
        spread_lev=1.0, margin_mode="unnetted",
    )
    static_short_perp_1010 = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "static_short_perp",
        spread_lev=1.0, margin_mode="netted", exec_price_overrides=overrides_1010,
    )

    # Bootstrap 90% CI on candidate (6 bps stress)
    diff_rf = [r - rf for r, rf in zip(cand_stress["dailyReturns"], cand_stress["rfReturns"])]
    boot_rf = block_bootstrap_ci(cand_stress["dates"], diff_rf, BOOTSTRAP_REPEATS, BOOTSTRAP_SEED_H13C)

    # 200 matched-block random controls
    rand_returns: list[float] = []
    rand_sharpes: list[float] = []
    for seed in range(1, RANDOM_RUNS + 1):
        ov = randomize_spread_blocks(cand_stress["weeklyDirs"], seed)
        r_sim = simulate_carry_spreads(
            calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
            holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
            w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
            direction_overrides=ov,
        )
        rand_returns.append(r_sim["metrics"]["totalReturnPct"])
        rand_sharpes.append(r_sim["metrics"]["excessSharpe"])
    rand_p95 = percentile(rand_returns, 0.95) or 0.0
    rand_p50 = percentile(rand_returns, 0.50) or 0.0
    cand_ret = cand_stress["metrics"]["totalReturnPct"]
    rand_beat = sum(1 for x in rand_returns if x >= cand_ret)

    # Stability neighbors (W ± 1 step, tau ± 1 step, spread_lev ∈ {0.5, 1.5})
    wi = W_GRID.index(w_star)
    ti = TAU_GRID.index(tau_star)
    neighbor_specs: list[dict[str, Any]] = []
    if wi > 0:
        neighbor_specs.append({"name": f"W={W_GRID[wi-1]}", "W": W_GRID[wi - 1], "tau": tau_star, "lev": 1.0})
    if wi < len(W_GRID) - 1:
        neighbor_specs.append({"name": f"W={W_GRID[wi+1]}", "W": W_GRID[wi + 1], "tau": tau_star, "lev": 1.0})
    if ti > 0:
        neighbor_specs.append({"name": f"tau={TAU_GRID[ti-1]}", "W": w_star, "tau": TAU_GRID[ti - 1], "lev": 1.0})
    if ti < len(TAU_GRID) - 1:
        neighbor_specs.append({"name": f"tau={TAU_GRID[ti+1]}", "W": w_star, "tau": TAU_GRID[ti + 1], "lev": 1.0})
    neighbor_specs.append({"name": "lev=0.5", "W": w_star, "tau": tau_star, "lev": 0.5})
    neighbor_specs.append({"name": "lev=1.5", "W": w_star, "tau": tau_star, "lev": 1.5})

    neighbors_out: list[dict[str, Any]] = []
    for ns in neighbor_specs:
        s_n = simulate_carry_spreads(
            calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
            holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
            w_window=ns["W"], tau_pct=ns["tau"], spread_lev=ns["lev"], margin_mode="netted",
        )
        neighbors_out.append({
            "name": ns["name"],
            "W": ns["W"],
            "tau": ns["tau"],
            "spreadLev": ns["lev"],
            "totalReturnPct": s_n["metrics"]["totalReturnPct"],
            "excessReturnPct": s_n["metrics"]["excessReturnPct"],
            "excessSharpe": s_n["metrics"]["excessSharpe"],
            "maxDrawdownPct": s_n["metrics"]["maxDrawdownPct"],
            "marginBreaches": s_n["metrics"]["marginBreaches"],
            "positiveExcess": s_n["metrics"]["excessReturnPct"] > 0,
        })

    # Cost sweep
    cost_sweep = []
    for bps in (0.0, 1.5, 3.0, 6.0, 10.0, 15.0, 20.0):
        s_c = simulate_carry_spreads(
            calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
            holdout_idx, end_idx, bps, "adaptive",
            w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
        )
        cost_sweep.append({
            "costBpsPerLegSide": bps,
            "totalReturnPct": s_c["metrics"]["totalReturnPct"],
            "excessReturnPct": s_c["metrics"]["excessReturnPct"],
            "excessSharpe": s_c["metrics"]["excessSharpe"],
        })

    # Realism sensitivities: integer 10M / 1M, 85% collateral, 13% annual tax
    int_10m = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
        initial_capital=10_000_000.0, integer_contracts=True,
    )
    int_1m = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
        initial_capital=1_000_000.0, integer_contracts=True,
    )
    coll_85 = simulate_carry_spreads(
        calendar, rusfar_pct, rf_daily, perp_by_date, fronts, imoexdiv_by_date,
        holdout_idx, end_idx, STRESS_COST_BPS, "adaptive",
        w_window=w_star, tau_pct=tau_star, spread_lev=1.0, margin_mode="netted",
        collateral_eff=0.85,
    )
    tax_strat = apply_rf_annual_tax(cand_stress["dates"], cand_stress["dailyReturns"])
    tax_coll85 = apply_rf_annual_tax(coll_85["dates"], coll_85["dailyReturns"])
    tax_rf = apply_rf_annual_tax(rf_only["dates"], rf_only["dailyReturns"])

    # Go/No-Go criteria evaluation
    m_c = cand_stress["metrics"]
    m_sp = static_short_perp["metrics"]
    m_lp = static_long_perp["metrics"]

    c1_pos = m_c["excessReturnPct"] > 0
    c2_boot = boot_rf["ci90LowBps"] > 0
    ok_sp = (m_c["excessSharpe"] >= m_sp["excessSharpe"]) or (
        m_c["excessSharpe"] >= m_sp["excessSharpe"] - 0.1
        and m_c["maxDrawdownPct"] <= m_sp["maxDrawdownPct"] * (2.0 / 3.0)
    )
    ok_lp = (m_c["excessSharpe"] >= m_lp["excessSharpe"]) or (
        m_c["excessSharpe"] >= m_lp["excessSharpe"] - 0.1
        and m_c["maxDrawdownPct"] <= m_lp["maxDrawdownPct"] * (2.0 / 3.0)
    )
    c3_sharpe = (m_c["excessSharpe"] > 0) and ok_sp and ok_lp
    c4_rand = m_c["totalReturnPct"] > rand_p95
    c5_act = m_c["rebalanceCount"] >= 36 and m_c["directionChanges"] >= 40
    c6_stab = (
        all(n["positiveExcess"] for n in neighbors_out)
        and cand_unnetted["metrics"]["excessReturnPct"] > 0
        and cand_1010["metrics"]["excessReturnPct"] > 0
    )
    c7_margin = m_c["marginBreaches"] == 0 and cand_unnetted["metrics"]["marginBreaches"] == 0

    criteria = {
        "c1_positiveExcessVsRusfar": c1_pos,
        "c2_bootstrap90LowGt0": c2_boot,
        "c3_sharpeVsStaticSpreads": c3_sharpe,
        "c3_detail_vsStaticShortPerp": ok_sp,
        "c3_detail_vsStaticLongPerp": ok_lp,
        "c4_aboveRandomP95": c4_rand,
        "c5_activity": c5_act,
        "c6_stabilityNeighborsUnnettedAnd1010": c6_stab,
        "c7_zeroMarginBreachesBothModels": c7_margin,
    }
    verdict = "go" if all(criteria.values()) else "no-go"

    return {
        "experiment": "H13c",
        "windows": {
            "devStart": calendar[dev_start_idx],
            "devEnd": calendar[dev_end_idx],
            "devDays": dev_end_idx - dev_start_idx + 1,
            "holdoutStart": calendar[holdout_idx],
            "holdoutEnd": calendar[end_idx],
            "holdoutDays": end_idx - holdout_idx + 1,
            "holdoutMonths": boot_rf["months"],
        },
        "mechanismAudit": {
            "dev": mech_dev,
            "holdout": mech_holdout,
            "spotCashAndCarryHoldout6bps": {
                "GLDRUB_TOM_plus_Short_GLDRUBF": spot_gld_holdout,
                "CNYRUB_TOM_plus_Short_CNYRUBF": spot_cny_holdout,
            },
        },
        "devGrid6bps": dev_grid,
        "selectedOnDev": {"W": w_star, "tau": tau_star},
        "holdoutCandidate": {
            "base3bps_netted": cand_base["metrics"],
            "stress6bps_netted": m_c,
            "stress6bps_unnetted": cand_unnetted["metrics"],
            "stress6bps_1010_netted": cand_1010["metrics"],
            "yearlyBreakdown_stress6bps_netted": compute_yearly_breakdown(
                cand_stress["dates"], cand_stress["dailyReturns"], cand_stress["rfReturns"]
            ),
        },
        "holdoutBenchmarks6bps": {
            "RUSFAR_100pct": rf_only["metrics"],
            "staticShortPerp_netted": m_sp,
            "staticShortPerp_unnetted": static_short_perp_unnetted["metrics"],
            "staticShortPerp_1010_netted": static_short_perp_1010["metrics"],
            "staticLongPerp_netted": m_lp,
        },
        "bootstrapVsRusfar": boot_rf,
        "randomControl": {
            "runs": RANDOM_RUNS,
            "medianReturnPct": round(rand_p50, 4),
            "p95ReturnPct": round(rand_p95, 4),
            "maxReturnPct": round(max(rand_returns), 4),
            "medianExcessSharpe": round(statistics.median(rand_sharpes), 4),
            "runsBeatingCandidate": rand_beat,
        },
        "neighborsStress6bps": neighbors_out,
        "costSweep": cost_sweep,
        "realismSensitivities6bps": {
            "integer10M": int_10m["metrics"],
            "integer1M": int_1m["metrics"],
            "collateral85pct": coll_85["metrics"],
            "afterTax13pctStrategy": tax_strat,
            "afterTax13pctCollateral85": tax_coll85,
            "afterTax13pctRusfar": tax_rf,
        },
        "criteria": criteria,
        "verdict": verdict,
    }


def main() -> None:
    h13_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    h13b_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tmp/h13b")
    h13c_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("tmp/h13c")
    out_path = Path(sys.argv[4]) if len(sys.argv) > 4 else Path("docs/research/h13c-results.json")

    res = run_h13c(h13_dir, h13b_dir, h13c_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    sel = res["selectedOnDev"]
    mc = res["holdoutCandidate"]["stress6bps_netted"]
    mu = res["holdoutCandidate"]["stress6bps_unnetted"]
    m10 = res["holdoutCandidate"]["stress6bps_1010_netted"]
    msp = res["holdoutBenchmarks6bps"]["staticShortPerp_netted"]
    mlp = res["holdoutBenchmarks6bps"]["staticLongPerp_netted"]

    print(f"=== H13c Selected on dev: W={sel['W']}, tau={sel['tau']} ===")
    print(f"Holdout ({res['windows']['holdoutStart']}..{res['windows']['holdoutEnd']}, 6 bps/leg/side stress):")
    print(
        f"  Candidate (netted 20%) : total={mc['totalReturnPct']:+.2f}% (CAGR {mc['cagrPct']:.2f}%), "
        f"RUSFAR={mc['rfTotalReturnPct']:+.2f}%, excess={mc['excessReturnPct']:+.2f} pp, "
        f"exSharpe={mc['excessSharpe']:.4f}, maxDD={mc['maxDrawdownPct']:.2f}%"
    )
    print(
        f"  Candidate (unnetted)   : total={mu['totalReturnPct']:+.2f}%, excess={mu['excessReturnPct']:+.2f} pp, "
        f"exSharpe={mu['excessSharpe']:.4f}, maxDD={mu['maxDrawdownPct']:.2f}%"
    )
    print(
        f"  Candidate (10:10 MSK)  : total={m10['totalReturnPct']:+.2f}%, excess={m10['excessReturnPct']:+.2f} pp, "
        f"exSharpe={m10['excessSharpe']:.4f}, hits={m10['execOverrideHits']}, misses={m10['execOverrideMisses']}"
    )
    print(
        f"  Static ShortPerp+LongQ : total={msp['totalReturnPct']:+.2f}%, excess={msp['excessReturnPct']:+.2f} pp, "
        f"exSharpe={msp['excessSharpe']:.4f}, maxDD={msp['maxDrawdownPct']:.2f}%"
    )
    print(
        f"  Static LongPerp+ShortQ : total={mlp['totalReturnPct']:+.2f}%, excess={mlp['excessReturnPct']:+.2f} pp, "
        f"exSharpe={mlp['excessSharpe']:.4f}, maxDD={mlp['maxDrawdownPct']:.2f}%"
    )
    print(
        f"  Bootstrap 90% CI: [{res['bootstrapVsRusfar']['ci90LowBps']:+.2f}, "
        f"{res['bootstrapVsRusfar']['ci90HighBps']:+.2f}] bps/day | "
        f"Random p95={res['randomControl']['p95ReturnPct']:+.2f}% "
        f"(beat: {res['randomControl']['runsBeatingCandidate']}/200)"
    )
    print(f"Criteria: {res['criteria']}")
    print(f"VERDICT: {res['verdict'].upper()}")
    print(f"Wrote {out_path}")


if __name__ == "__main__":
    main()
