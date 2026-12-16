"""H14: Tactical rotation of Russian spot asset classes on MOEX (1x spot, zero leverage):
- Equities (net of 13% div tax): `MCFTRR`
- OFZ Government Bonds (coupons reinvested): `RGBITR`
- Spot Gold in RUB: `GLDRUB_TOM`
- Money Market Cash: `MOEXREPO` (2014..2018-01-08) -> `RUSFAR` (2018-01-09..2026-11-30)

Implements the preregistered protocol in `docs/research/h14-protocol.md`:
- Strict 1-day execution lag (signal at close of last trading day of month m-1,
  executed at close of first trading day of month m — zero look-ahead).
- Honest market-halt handling (e.g., March 2022 MOEX halt freezes halted assets until reopen).
- Parameter selection strictly on dev (`2015-01-05..2020-12-30`, 12 configs),
  one-shot unseen holdout (`2021-01-04..2026-11-30`, 71 months, 20 bps/side stress).
- Realism sensitivities: ETF TER drag (`TMOS 0.75%`, `SBGB 0.60%`, `LQDT 0.35%`, `GLDRUB_TOM 0%`),
  annual 13% NDFL vs IIS-3 (0% capital gains tax), break-even cost sweep, and CPI comparison.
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

from h13 import calendar_gaps, is_finite_num, is_pos_finite, percentile, row_to_dict
from h13a import (
    BOOTSTRAP_REPEATS,
    INITIAL_CAPITAL_RUB,
    RANDOM_RUNS,
    block_bootstrap_ci,
    compute_performance_metrics,
    compute_rf_daily_returns,
)
from h13b import apply_rf_annual_tax, compute_yearly_breakdown
from h14_data import DEV_START, END_DATE, HOLDOUT_START

RISKY_ASSETS: tuple[str, ...] = ("MCFTRR", "RGBITR", "GLDRUB_TOM")
ALL_SLOTS: tuple[str, ...] = ("MCFTRR", "RGBITR", "GLDRUB_TOM", "CASH")

MODES: tuple[str, ...] = ("equal_pass", "top2", "top1")
LOOKBACK_MONTHS: tuple[int, ...] = (3, 6, 9, 12)
DAYS_PER_MONTH = 21

BASE_COST_BPS = 10.0
STRESS_COST_BPS = 20.0
BOOTSTRAP_SEED_H14 = 20261219
RUSFAR_SPLICE_DATE = "2018-01-09"

# Realistic annual ETF TER drag (%)
ETF_TER_PCT: dict[str, float] = {
    "MCFTRR": 0.75,      # TMOS / EQMX
    "RGBITR": 0.60,      # SBGB
    "GLDRUB_TOM": 0.00,  # Direct spot gold on MOEX CETS
    "CASH": 0.35,        # LQDT / TMON
}


def load_close_map(block: dict[str, Any]) -> dict[str, float]:
    cols = block["columns"]
    out: dict[str, float] = {}
    for raw in block["data"]:
        rd = row_to_dict(cols, raw)
        dt = rd.get("TRADEDATE")
        cl = rd.get("CLOSE")
        if dt and is_pos_finite(cl):
            out[str(dt)] = float(cl)
    return out


def build_h14_dataset(data_dir: Path) -> dict[str, Any]:
    raw_maps = {
        name: load_close_map(json.loads((data_dir / f"{name}.json").read_text(encoding="utf-8")))
        for name in ("MCFTRR", "RGBITR", "RUGBITR10Y", "GLDRUB_TOM")
    }
    moexrepo_map = load_close_map(json.loads((data_dir / "MOEXREPO.json").read_text(encoding="utf-8")))
    rusfar_map = load_close_map(json.loads((data_dir / "RUSFAR.json").read_text(encoding="utf-8")))

    all_dates = sorted({
        dt for name in RISKY_ASSETS for dt in raw_maps[name]
        if "2014-01-06" <= dt <= END_DATE
    })

    # Splice MOEXREPO (< 2018-01-09) + RUSFAR (>= 2018-01-09)
    rate_pct: list[float] = []
    last_rate = moexrepo_map[min(moexrepo_map.keys())]
    rate_exact_hits = 0
    for dt in all_dates:
        src = moexrepo_map if dt < RUSFAR_SPLICE_DATE else rusfar_map
        if dt in src:
            last_rate = src[dt]
            rate_exact_hits += 1
        rate_pct.append(last_rate)

    rf_daily = compute_rf_daily_returns(all_dates, rate_pct)
    cash_index = [1.0]
    for i in range(1, len(all_dates)):
        cash_index.append(cash_index[-1] * (1.0 + rf_daily[i]))

    # Raw closes (None when halted/untraded) + carried-forward closes for signal lookback
    raw_closes: dict[str, list[float | None]] = {}
    ffill_closes: dict[str, list[float | None]] = {}
    for name in ("MCFTRR", "RGBITR", "RUGBITR10Y", "GLDRUB_TOM"):
        mp = raw_maps[name]
        rc: list[float | None] = []
        fc: list[float | None] = []
        last_v: float | None = None
        for dt in all_dates:
            v = mp.get(dt)
            rc.append(v)
            if v is not None:
                last_v = v
            fc.append(last_v)
        raw_closes[name] = rc
        ffill_closes[name] = fc

    # Audit data coverage across dev & holdout
    dev_idx = next(i for i, d in enumerate(all_dates) if d >= DEV_START)
    holdout_idx = next(i for i, d in enumerate(all_dates) if d >= HOLDOUT_START)
    audit: dict[str, Any] = {
        "totalCalendarDays": len(all_dates),
        "firstDate": all_dates[0],
        "lastDate": all_dates[-1],
        "rateExactMatchPct": round(100.0 * rate_exact_hits / max(1, len(all_dates)), 2),
        "series": {},
    }
    for name in RISKY_ASSETS:
        valid_all = [all_dates[i] for i, v in enumerate(raw_closes[name]) if v is not None]
        valid_dev = sum(1 for v in raw_closes[name][dev_idx:holdout_idx] if v is not None)
        valid_ho = sum(1 for v in raw_closes[name][holdout_idx:] if v is not None)
        audit["series"][name] = {
            "totalValidDays": len(valid_all),
            "devCoveragePct": round(100.0 * valid_dev / max(1, holdout_idx - dev_idx), 2),
            "holdoutCoveragePct": round(100.0 * valid_ho / max(1, len(all_dates) - holdout_idx), 2),
            "gaps10PlusDays": calendar_gaps(valid_all, 10),
        }

    return {
        "calendar": all_dates,
        "ratePct": rate_pct,
        "rfDaily": rf_daily,
        "cashIndex": cash_index,
        "rawCloses": raw_closes,
        "ffillCloses": ffill_closes,
        "devIdx": dev_idx,
        "holdoutIdx": holdout_idx,
        "audit": audit,
    }


def is_new_month(calendar: list[str], idx: int, start_idx: int) -> bool:
    if idx == start_idx:
        return True
    return calendar[idx][:7] != calendar[idx - 1][:7]


def compute_monthly_target_weights(
    sig_idx: int,
    ffill_closes: dict[str, list[float | None]],
    cash_index: list[float],
    mode: str,
    lookback_months: int,
) -> dict[str, float]:
    """Compute target portfolio weights strictly using data `<= sig_idx`."""
    lb_days = lookback_months * DAYS_PER_MONTH
    prev_idx = sig_idx - lb_days
    if prev_idx < 0:
        return {s: (1.0 if s == "CASH" else 0.0) for s in ALL_SLOTS}

    rf_ret = cash_index[sig_idx] / cash_index[prev_idx] - 1.0
    excess: dict[str, float] = {}
    for a in RISKY_ASSETS:
        c_now = ffill_closes[a][sig_idx]
        c_prev = ffill_closes[a][prev_idx]
        if c_now is not None and c_prev is not None and c_prev > 0:
            r_a = c_now / c_prev - 1.0
            excess[a] = r_a - rf_ret

    passing = sorted(
        [a for a, ex in excess.items() if ex > 0.0],
        key=lambda a: excess[a],
        reverse=True,
    )
    weights = {s: 0.0 for s in ALL_SLOTS}
    if mode == "equal_pass":
        for a in passing:
            weights[a] = 1.0 / len(RISKY_ASSETS)
    elif mode == "top2":
        for a in passing[:2]:
            weights[a] = 0.5
    elif mode == "top1":
        if passing:
            weights[passing[0]] = 1.0
    else:
        raise ValueError(f"Unknown mode: {mode}")

    weights["CASH"] = max(0.0, 1.0 - sum(weights[a] for a in RISKY_ASSETS))
    return weights


def apply_halt_constraints(
    current_vals: dict[str, float],
    target_weights: dict[str, float],
    tradable_today: dict[str, bool],
) -> dict[str, float]:
    """Enforce market halts: halted held assets stay frozen; halted unheld assets cannot be bought."""
    total_eq = sum(current_vals.values())
    if total_eq <= 0:
        return {s: 0.0 for s in ALL_SLOTS}

    frozen_vals: dict[str, float] = {}
    for a in RISKY_ASSETS:
        if not tradable_today[a] and current_vals[a] > 0:
            frozen_vals[a] = current_vals[a]

    frozen_total = sum(frozen_vals.values())
    avail_eq = max(0.0, total_eq - frozen_total)

    # Filter target weights: zero out halted assets and redirect their target weight to CASH
    adj_w: dict[str, float] = {s: 0.0 for s in ALL_SLOTS}
    for a in RISKY_ASSETS:
        if a in frozen_vals:
            continue
        if tradable_today[a]:
            adj_w[a] = target_weights.get(a, 0.0)
        else:
            adj_w["CASH"] += target_weights.get(a, 0.0)
    adj_w["CASH"] += target_weights.get("CASH", 0.0)

    w_sum = sum(adj_w.values())
    new_vals = {s: 0.0 for s in ALL_SLOTS}
    for a, fv in frozen_vals.items():
        new_vals[a] = fv
    if w_sum > 0 and avail_eq > 0:
        for s, w in adj_w.items():
            if s not in frozen_vals:
                new_vals[s] = avail_eq * (w / w_sum)
    else:
        new_vals["CASH"] += avail_eq
    return new_vals


def simulate_h14(
    dataset: dict[str, Any],
    start_idx: int,
    end_idx: int,
    cost_bps: float,
    strategy_kind: str,
    mode: str = "equal_pass",
    lookback_months: int = 6,
    initial_capital: float = INITIAL_CAPITAL_RUB,
    apply_ter: bool = False,
    weight_overrides: list[dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Run exact daily mark-to-market simulation with monthly rebalance (1-day execution lag)."""
    calendar: list[str] = dataset["calendar"]
    rf_daily: list[float] = dataset["rfDaily"]
    cash_index: list[float] = dataset["cashIndex"]
    raw_closes: dict[str, list[float | None]] = dataset["rawCloses"]
    ffill_closes: dict[str, list[float | None]] = dataset["ffillCloses"]

    cost_rate = cost_bps / 10_000.0
    vals: dict[str, float] = {s: (float(initial_capital) if s == "CASH" else 0.0) for s in ALL_SLOTS}
    last_traded_px: dict[str, float | None] = {a: ffill_closes[a][start_idx - 1] if start_idx > 0 else None for a in RISKY_ASSETS}

    dates_out: list[str] = []
    equities: list[float] = []
    daily_returns: list[float] = []
    rf_returns: list[float] = []
    monthly_weights_log: list[dict[str, float]] = []

    rebalance_count = 0
    slot_switches = 0
    halt_freezes = 0
    total_turnover_rub = 0.0
    total_costs_rub = 0.0
    asset_pnl: dict[str, float] = {s: 0.0 for s in ALL_SLOTS}
    time_in_slot: dict[str, float] = {s: 0.0 for s in ALL_SLOTS}
    prev_target_w: dict[str, float] = {s: (1.0 if s == "CASH" else 0.0) for s in ALL_SLOTS}

    month_idx = -1

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = sum(vals.values())

        # 1. Daily mark-to-market from t-1 -> CLOSE(t)
        if t > start_idx:
            delta_days = (date.fromisoformat(calendar[t]) - date.fromisoformat(calendar[t - 1])).days
            # Cash accrues RF (minus TER if enabled)
            c_ter = (ETF_TER_PCT["CASH"] / 100.0) * (delta_days / 365.0) if apply_ter else 0.0
            c_inc = vals["CASH"] * (rf_daily[t] - c_ter)
            vals["CASH"] += c_inc
            asset_pnl["CASH"] += c_inc

            for a in RISKY_ASSETS:
                px_now = raw_closes[a][t]
                if px_now is not None:
                    px_prev = last_traded_px[a]
                    if vals[a] > 0 and px_prev is not None and px_prev > 0:
                        a_ter = (ETF_TER_PCT[a] / 100.0) * (delta_days / 365.0) if apply_ter else 0.0
                        a_ret = (px_now / px_prev - 1.0) - a_ter
                        a_inc = vals[a] * a_ret
                        vals[a] += a_inc
                        asset_pnl[a] += a_inc
                    last_traded_px[a] = px_now
        else:
            for a in RISKY_ASSETS:
                if raw_closes[a][t] is not None:
                    last_traded_px[a] = raw_closes[a][t]

        # 2. Monthly rebalance at CLOSE(t) using signal strictly from CLOSE(t-1)
        if is_new_month(calendar, t, start_idx):
            rebalance_count += 1
            month_idx += 1
            if strategy_kind == "rotation":
                if weight_overrides is not None:
                    t_w = weight_overrides[month_idx]
                else:
                    t_w = compute_monthly_target_weights(t - 1, ffill_closes, cash_index, mode, lookback_months)
            elif strategy_kind == "rusfar_only":
                t_w = {"MCFTRR": 0.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 1.0}
            elif strategy_kind == "mcftrr_bh":
                t_w = {"MCFTRR": 1.0, "RGBITR": 0.0, "GLDRUB_TOM": 0.0, "CASH": 0.0}
            elif strategy_kind == "rgbitr_bh":
                t_w = {"MCFTRR": 0.0, "RGBITR": 1.0, "GLDRUB_TOM": 0.0, "CASH": 0.0}
            elif strategy_kind == "gold_bh":
                t_w = {"MCFTRR": 0.0, "RGBITR": 0.0, "GLDRUB_TOM": 1.0, "CASH": 0.0}
            elif strategy_kind == "ew3_bh":
                t_w = {"MCFTRR": 1.0 / 3.0, "RGBITR": 1.0 / 3.0, "GLDRUB_TOM": 1.0 / 3.0, "CASH": 0.0}
            elif strategy_kind == "bal_40_40_20":
                t_w = {"MCFTRR": 0.40, "RGBITR": 0.40, "GLDRUB_TOM": 0.0, "CASH": 0.20}
            else:
                raise ValueError(f"Unknown strategy_kind: {strategy_kind}")

            monthly_weights_log.append(dict(t_w))
            for a in RISKY_ASSETS:
                if abs(t_w[a] - prev_target_w[a]) > 1e-6:
                    slot_switches += 1
            prev_target_w = dict(t_w)

            tradable_today = {a: (raw_closes[a][t] is not None) for a in RISKY_ASSETS}
            for a in RISKY_ASSETS:
                if not tradable_today[a] and vals[a] > 0:
                    halt_freezes += 1

            # For buy-and-hold single-asset benchmarks, only enter on start_idx (no artificial rebal churn)
            if strategy_kind in ("mcftrr_bh", "rgbitr_bh", "gold_bh") and t > start_idx:
                pass
            else:
                new_vals = apply_halt_constraints(vals, t_w, tradable_today)
                # Full two-sided turnover across all 4 instruments (sell old + buy new)
                turnover = sum(abs(new_vals[s] - vals[s]) for s in ALL_SLOTS)
                cost = turnover * cost_rate
                eq_before_cost = sum(new_vals.values())
                if eq_before_cost > 0 and cost > 0:
                    scale = max(0.0, eq_before_cost - cost) / eq_before_cost
                    vals = {s: v * scale for s, v in new_vals.items()}
                else:
                    vals = new_vals
                total_turnover_rub += turnover
                total_costs_rub += cost

        eq_end = sum(vals.values())
        if eq_end > 0:
            for s in ALL_SLOTS:
                time_in_slot[s] += vals[s] / eq_end

        dates_out.append(dt)
        equities.append(eq_end)
        daily_returns.append((eq_end / eq_prev - 1.0) if eq_prev > 0 else 0.0)
        rf_returns.append(0.0 if t == start_idx else rf_daily[t])

    n_days = max(1, len(dates_out))
    metrics = compute_performance_metrics(dates_out, equities, daily_returns, rf_returns, initial_capital)
    metrics.update({
        "rebalanceCount": rebalance_count,
        "slotSwitches": slot_switches,
        "haltFreezes": halt_freezes,
        "totalTurnoverRub": round(total_turnover_rub, 2),
        "totalCostsRub": round(total_costs_rub, 2),
        "avgWeightsPct": {s: round(100.0 * time_in_slot[s] / n_days, 2) for s in ALL_SLOTS},
        "assetGrossPnlRub": {s: round(v, 2) for s, v in asset_pnl.items()},
    })
    return {
        "metrics": metrics,
        "dates": dates_out,
        "equities": equities,
        "dailyReturns": daily_returns,
        "rfReturns": rf_returns,
        "monthlyWeights": monthly_weights_log,
    }


def randomize_monthly_weights(monthly_weights: list[dict[str, float]], seed: int) -> list[dict[str, float]]:
    """Permute contiguous runs of identical allocation vectors and randomly remap risky asset labels,
    preserving exact cash exposure, concentration, and switching count."""
    rng = random.Random(seed)
    runs: list[tuple[dict[str, float], int]] = []
    i = 0
    while i < len(monthly_weights):
        j = i + 1
        while j < len(monthly_weights) and monthly_weights[j] == monthly_weights[i]:
            j += 1
        runs.append((monthly_weights[i], j - i))
        i = j
    rng.shuffle(runs)
    out: list[dict[str, float]] = []
    for w_dict, ln in runs:
        perm = list(RISKY_ASSETS)
        rng.shuffle(perm)
        remapped = {perm[idx]: w_dict[RISKY_ASSETS[idx]] for idx in range(len(RISKY_ASSETS))}
        remapped["CASH"] = w_dict["CASH"]
        for _ in range(ln):
            out.append(remapped)
    return out


def run_h14(data_dir: Path) -> dict[str, Any]:
    ds = build_h14_dataset(data_dir)
    dev_start = ds["devIdx"]
    holdout_start = ds["holdoutIdx"]
    dev_end = holdout_start - 1
    end_idx = len(ds["calendar"]) - 1

    # 1. Dev grid search (12 configs, strictly on 2015-01-05..2020-12-30 at 20 bps stress)
    dev_grid: list[dict[str, Any]] = []
    for mode in MODES:
        for lb in LOOKBACK_MONTHS:
            sim_d = simulate_h14(ds, dev_start, dev_end, STRESS_COST_BPS, "rotation", mode=mode, lookback_months=lb)
            m = sim_d["metrics"]
            dev_grid.append({
                "mode": mode,
                "lookbackMonths": lb,
                "totalReturnPct": m["totalReturnPct"],
                "rfTotalReturnPct": m["rfTotalReturnPct"],
                "excessReturnPct": m["excessReturnPct"],
                "cagrPct": m["cagrPct"],
                "excessSharpe": m["excessSharpe"],
                "maxDrawdownPct": m["maxDrawdownPct"],
                "slotSwitches": m["slotSwitches"],
            })
    best_dev = max(dev_grid, key=lambda x: (x["excessSharpe"], x["excessReturnPct"]))
    mode_star = str(best_dev["mode"])
    lb_star = int(best_dev["lookbackMonths"])

    # 2. One-shot holdout evaluation (`2021-01-04..2026-11-30`)
    cand_base = simulate_h14(ds, holdout_start, end_idx, BASE_COST_BPS, "rotation", mode=mode_star, lookback_months=lb_star)
    cand_stress = simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, "rotation", mode=mode_star, lookback_months=lb_star)
    cand_ter = simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, "rotation", mode=mode_star, lookback_months=lb_star, apply_ter=True)

    # Full 12-year curve (2015..2026) strictly for yearly diagnostics
    full_12y = simulate_h14(ds, dev_start, end_idx, STRESS_COST_BPS, "rotation", mode=mode_star, lookback_months=lb_star)

    # 3. Passive benchmarks on holdout (`20 bps/side` stress)
    bench_kinds = {
        "RUSFAR_100pct": "rusfar_only",
        "MCFTRR_BH": "mcftrr_bh",
        "RGBITR_BH": "rgbitr_bh",
        "GOLD_BH": "gold_bh",
        "EW3_BH": "ew3_bh",
        "BAL_40_40_20": "bal_40_40_20",
    }
    benchmarks_sim = {
        name: simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, kind)
        for name, kind in bench_kinds.items()
    }
    benchmarks_ter = {
        name: simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, kind, apply_ter=True)["metrics"]
        for name, kind in bench_kinds.items()
    }

    # 4. Block bootstrap 90% CI on daily excess return (r_strat - r_rf)
    diff_rf = [r - rf for r, rf in zip(cand_stress["dailyReturns"], cand_stress["rfReturns"])]
    boot_rf = block_bootstrap_ci(cand_stress["dates"], diff_rf, BOOTSTRAP_REPEATS, BOOTSTRAP_SEED_H14)

    # 5. 200 matched-block random controls
    rand_returns: list[float] = []
    rand_sharpes: list[float] = []
    for seed in range(1, RANDOM_RUNS + 1):
        ov = randomize_monthly_weights(cand_stress["monthlyWeights"], seed)
        r_sim = simulate_h14(
            ds, holdout_start, end_idx, STRESS_COST_BPS, "rotation",
            mode=mode_star, lookback_months=lb_star, weight_overrides=ov,
        )
        rand_returns.append(r_sim["metrics"]["totalReturnPct"])
        rand_sharpes.append(r_sim["metrics"]["excessSharpe"])
    rand_p95 = percentile(rand_returns, 0.95) or 0.0
    rand_p50 = percentile(rand_returns, 0.50) or 0.0
    cand_ret = cand_stress["metrics"]["totalReturnPct"]
    rand_beat = sum(1 for x in rand_returns if x >= cand_ret)

    # 6. Stability neighbors (L ± 1 step keeping mode*, and both other modes at L*)
    li = LOOKBACK_MONTHS.index(lb_star)
    neighbor_specs: list[dict[str, Any]] = []
    if li > 0:
        neighbor_specs.append({"name": f"L={LOOKBACK_MONTHS[li-1]}m", "mode": mode_star, "L": LOOKBACK_MONTHS[li - 1]})
    if li < len(LOOKBACK_MONTHS) - 1:
        neighbor_specs.append({"name": f"L={LOOKBACK_MONTHS[li+1]}m", "mode": mode_star, "L": LOOKBACK_MONTHS[li + 1]})
    for m_alt in MODES:
        if m_alt != mode_star:
            neighbor_specs.append({"name": f"mode={m_alt}", "mode": m_alt, "L": lb_star})

    neighbors_out: list[dict[str, Any]] = []
    for ns in neighbor_specs:
        s_n = simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, "rotation", mode=ns["mode"], lookback_months=ns["L"])
        neighbors_out.append({
            "name": ns["name"],
            "mode": ns["mode"],
            "lookbackMonths": ns["L"],
            "totalReturnPct": s_n["metrics"]["totalReturnPct"],
            "excessReturnPct": s_n["metrics"]["excessReturnPct"],
            "cagrPct": s_n["metrics"]["cagrPct"],
            "excessSharpe": s_n["metrics"]["excessSharpe"],
            "maxDrawdownPct": s_n["metrics"]["maxDrawdownPct"],
            "positiveExcess": s_n["metrics"]["excessReturnPct"] > 0,
        })

    # 7. Cost sweep (0..100 bps/side)
    cost_sweep = []
    for bps in (0.0, 10.0, 20.0, 40.0, 60.0, 80.0, 100.0):
        s_c = simulate_h14(ds, holdout_start, end_idx, bps, "rotation", mode=mode_star, lookback_months=lb_star)
        cost_sweep.append({
            "costBpsPerSide": bps,
            "totalReturnPct": s_c["metrics"]["totalReturnPct"],
            "excessReturnPct": s_c["metrics"]["excessReturnPct"],
            "excessSharpe": s_c["metrics"]["excessSharpe"],
        })

    # 8. Tax sensitivities (Regular account 13% annual NDFL vs IIS-3 0% capital gains tax)
    tax_strat = apply_rf_annual_tax(cand_stress["dates"], cand_stress["dailyReturns"])
    tax_strat_ter = apply_rf_annual_tax(cand_ter["dates"], cand_ter["dailyReturns"])
    tax_rf = apply_rf_annual_tax(benchmarks_sim["RUSFAR_100pct"]["dates"], benchmarks_sim["RUSFAR_100pct"]["dailyReturns"])
    rf_ter_sim = simulate_h14(ds, holdout_start, end_idx, STRESS_COST_BPS, "rusfar_only", apply_ter=True)
    tax_rf_ter = apply_rf_annual_tax(rf_ter_sim["dates"], rf_ter_sim["dailyReturns"])

    # 9. Go/No-Go Criteria (all 7 preregistered criteria on holdout 2021-2026 at 20 bps stress)
    mc = cand_stress["metrics"]
    b_m = {k: v["metrics"] for k, v in benchmarks_sim.items()}

    c1_beats_core = (
        mc["totalReturnPct"] > b_m["RUSFAR_100pct"]["totalReturnPct"]
        and mc["totalReturnPct"] > b_m["MCFTRR_BH"]["totalReturnPct"]
        and mc["totalReturnPct"] > b_m["RGBITR_BH"]["totalReturnPct"]
    )
    c2_boot = boot_rf["ci90LowBps"] > 0

    def sharpe_ok(b_metric: dict[str, Any]) -> bool:
        return (mc["excessSharpe"] >= b_metric["excessSharpe"]) or (
            mc["excessSharpe"] >= b_metric["excessSharpe"] - 0.1
            and mc["maxDrawdownPct"] <= b_metric["maxDrawdownPct"] * (2.0 / 3.0)
        )

    c3_details = {k: sharpe_ok(b_m[k]) for k in ("MCFTRR_BH", "RGBITR_BH", "EW3_BH", "BAL_40_40_20")}
    c3_sharpe = (mc["excessSharpe"] > 0) and all(c3_details.values())
    c4_rand = mc["totalReturnPct"] > rand_p95
    c5_act = mc["rebalanceCount"] >= 36 and mc["slotSwitches"] >= 20
    c6_stab = all(n["positiveExcess"] for n in neighbors_out)
    c7_dd = mc["maxDrawdownPct"] < b_m["MCFTRR_BH"]["maxDrawdownPct"]

    criteria = {
        "c1_beatsRusfarMcftrrRgbitr": c1_beats_core,
        "c2_bootstrap90LowGt0": c2_boot,
        "c3_sharpeVsAllBenchmarks": c3_sharpe,
        "c3_details": c3_details,
        "c4_aboveRandomP95": c4_rand,
        "c5_activity": c5_act,
        "c6_allNeighborsPositive": c6_stab,
        "c7_lowerMaxDdThanEquities": c7_dd,
    }
    verdict = "go" if (c1_beats_core and c2_boot and c3_sharpe and c4_rand and c5_act and c6_stab and c7_dd) else "no-go"

    return {
        "experiment": "H14",
        "dataAudit": ds["audit"],
        "windows": {
            "warmupStart": ds["calendar"][0],
            "devStart": ds["calendar"][dev_start],
            "devEnd": ds["calendar"][dev_end],
            "devDays": dev_end - dev_start + 1,
            "holdoutStart": ds["calendar"][holdout_start],
            "holdoutEnd": ds["calendar"][end_idx],
            "holdoutDays": end_idx - holdout_start + 1,
            "holdoutMonths": boot_rf["months"],
        },
        "devGrid20bps": dev_grid,
        "selectedOnDev": {"mode": mode_star, "lookbackMonths": lb_star},
        "holdoutCandidate": {
            "base10bps": cand_base["metrics"],
            "stress20bps": mc,
            "stress20bps_withTer": cand_ter["metrics"],
        },
        "yearlyBreakdown2015_2026_20bps": compute_yearly_breakdown(
            full_12y["dates"], full_12y["dailyReturns"], full_12y["rfReturns"]
        ),
        "holdoutBenchmarks20bps": b_m,
        "holdoutBenchmarks20bps_withTer": benchmarks_ter,
        "bootstrapVsRusfar": boot_rf,
        "randomControl": {
            "runs": RANDOM_RUNS,
            "medianReturnPct": round(rand_p50, 4),
            "p95ReturnPct": round(rand_p95, 4),
            "maxReturnPct": round(max(rand_returns), 4),
            "medianExcessSharpe": round(statistics.median(rand_sharpes), 4),
            "runsBeatingCandidate": rand_beat,
        },
        "neighborsStress20bps": neighbors_out,
        "costSweep": cost_sweep,
        "taxSensitivities": {
            "regular13pct_strategy_noTer": tax_strat,
            "regular13pct_strategy_withTer": tax_strat_ter,
            "iis3_0pct_strategy_withTer": {
                "totalReturnPct": round(cand_ter["metrics"]["totalReturnPct"], 2),
                "cagrPct": round(cand_ter["metrics"]["cagrPct"], 2),
            },
            "regular13pct_rusfar_noTer": tax_rf,
            "regular13pct_rusfar_withTer": tax_rf_ter,
            "iis3_0pct_rusfar_withTer": {
                "totalReturnPct": round(rf_ter_sim["metrics"]["totalReturnPct"], 2),
                "cagrPct": round(rf_ter_sim["metrics"]["cagrPct"], 2),
            },
        },
        "criteria": criteria,
        "verdict": verdict,
    }


def main() -> None:
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h14")
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h14-results.json")

    res = run_h14(data_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    sel = res["selectedOnDev"]
    mc = res["holdoutCandidate"]["stress20bps"]
    mter = res["holdoutCandidate"]["stress20bps_withTer"]
    bm = res["holdoutBenchmarks20bps"]
    print(f"=== H14 Selected on dev (2015-2020): mode={sel['mode']}, L={sel['lookbackMonths']}m ===")
    print(f"Holdout ({res['windows']['holdoutStart']}..{res['windows']['holdoutEnd']}, 20 bps/side stress):")
    print(
        f"  Candidate        : total={mc['totalReturnPct']:+.2f}% (CAGR {mc['cagrPct']:.2f}%), "
        f"RUSFAR={mc['rfTotalReturnPct']:+.2f}%, excess={mc['excessReturnPct']:+.2f} pp, "
        f"exSharpe={mc['excessSharpe']:.4f}, maxDD={mc['maxDrawdownPct']:.2f}%, freezes={mc['haltFreezes']}"
    )
    print(
        f"  Candidate + TER  : total={mter['totalReturnPct']:+.2f}% (CAGR {mter['cagrPct']:.2f}%), "
        f"maxDD={mter['maxDrawdownPct']:.2f}%"
    )
    for b_name in ("RUSFAR_100pct", "MCFTRR_BH", "RGBITR_BH", "GOLD_BH", "EW3_BH", "BAL_40_40_20"):
        b = bm[b_name]
        print(
            f"  {b_name:<15}: total={b['totalReturnPct']:+.2f}% (CAGR {b['cagrPct']:.2f}%), "
            f"exSharpe={b['excessSharpe']:.4f}, maxDD={b['maxDrawdownPct']:.2f}%"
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
