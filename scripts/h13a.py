"""H13a: Cross-asset time-series momentum (long/short) on MOEX FORTS dated futures.

Implements the preregistered protocol in `docs/research/h13a-protocol.md`:
- Uses frozen MOEX ISS snapshots in `tmp/h13/`.
- Exact intra-contract signal returns (no rollover price-jump artifacts).
- Exact MOEX FORTS daily ruble variation margin (`qty * delta_price * rub_mult`).
- RUSFAR calendar-day accrual on free margin (`equity - 0.20 * gross_notional`).
- Parameter selection strictly on dev (`<= 2023-12-31`), one-shot holdout (`2024-01-01..2026-11-30`).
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
    HOLDOUT_START,
    build_forts_calendar,
    build_front_schedule,
    implied_multipliers,
    is_finite_num,
    is_pos_finite,
    is_valid_bar,
    percentile,
    row_to_dict,
)
from h13_data import DATED_SERIES, END_DATE, START_DATE

LOOKBACK_GRID = [20, 60, 120]
TARGET_VOL_GRID = [0.10, 0.15, 0.20]
VOL_WINDOW = 20
VOL_FLOOR = 0.05
MAX_SINGLE_WEIGHT = 0.50
MAX_GROSS_LEVERAGE = 2.0
MARGIN_RATE = 0.20
BASE_COST_BPS = 3.0
STRESS_COST_BPS = 6.0
INITIAL_CAPITAL_RUB = 10_000_000.0
RANDOM_RUNS = 200
BOOTSTRAP_REPEATS = 10_000
BOOTSTRAP_SEED = 20261216


def build_rusfar_series(benchmarks: dict[str, Any], calendar: list[str]) -> list[float]:
    """Carry forward the latest published RUSFAR rate onto every FORTS trading day."""
    cols = benchmarks["RUSFAR"]["columns"]
    rows = [row_to_dict(cols, r) for r in benchmarks["RUSFAR"]["data"]]
    by_date = {
        r["TRADEDATE"]: float(r["CLOSE"])
        for r in rows
        if is_finite_num(r.get("CLOSE")) and float(r["CLOSE"]) >= 0
    }
    sorted_dates = sorted(by_date.keys())
    if not sorted_dates:
        raise ValueError("RUSFAR benchmark is empty")

    # Initial rate before first published date (2020-01-03..08 before 2020-01-09)
    last_rate = by_date[sorted_dates[0]]
    out: list[float] = []
    for dt in calendar:
        if dt in by_date:
            last_rate = by_date[dt]
        out.append(last_rate)
    return out


def compute_rf_daily_returns(calendar: list[str], rusfar_pct: list[float]) -> list[float]:
    """Daily RUSFAR return from t-1 to t using actual calendar days / 365."""
    out = [0.0]
    for i in range(1, len(calendar)):
        delta_days = (date.fromisoformat(calendar[i]) - date.fromisoformat(calendar[i - 1])).days
        out.append((rusfar_pct[i - 1] / 100.0) * (delta_days / 365.0))
    return out


def row_multiplier(row: dict[str, Any]) -> float:
    m_oi, m_val = implied_multipliers(row)
    if m_oi is not None:
        return m_oi
    if m_val is not None:
        return m_val
    raise ValueError(f"Cannot recover ruble multiplier for {row.get('SECID')} on {row.get('TRADEDATE')}")


def build_signal_series(
    daily_front: list[dict[str, Any] | None],
    calendar: list[str],
) -> tuple[list[float | None], list[float | None]]:
    """Compute intra-contract simple and log daily returns without rollover jumps.

    On a rollover day `t` where `front[t] != front[t-1]`, uses the outgoing contract's
    `close(t) / close(t-1)` so the return reflects pure price movement inside one contract.
    """
    n = len(calendar)
    simple_rets: list[float | None] = [None] * n
    log_rets: list[float | None] = [None] * n
    last_valid_by_secid: dict[str, float] = {}

    for i, dt in enumerate(calendar):
        curr = daily_front[i]
        prev = daily_front[i - 1] if i > 0 else None

        if curr is None:
            continue

        # Which contract provides today's intra-contract return?
        ret_contract = prev if (prev is not None and prev["secid"] != curr["secid"]) else curr
        ret_row = ret_contract["by_date"].get(dt) if ret_contract is not None else None
        if is_valid_bar(ret_row):
            assert ret_row is not None
            sec = ret_contract["secid"]
            c_now = float(ret_row["CLOSE"])
            c_prev = last_valid_by_secid.get(sec)
            if c_prev is not None and c_prev > 0:
                simple_rets[i] = (c_now - c_prev) / c_prev
                log_rets[i] = math.log(c_now / c_prev)

        # Update last valid close for both outgoing (if any) and current contracts
        if prev is not None and prev["secid"] != curr["secid"]:
            p_row = prev["by_date"].get(dt)
            if is_valid_bar(p_row):
                assert p_row is not None
                last_valid_by_secid[prev["secid"]] = float(p_row["CLOSE"])
        c_row = curr["by_date"].get(dt)
        if is_valid_bar(c_row):
            assert c_row is not None
            last_valid_by_secid[curr["secid"]] = float(c_row["CLOSE"])

    return simple_rets, log_rets


def is_new_week(calendar: list[str], idx: int, start_idx: int) -> bool:
    if idx == start_idx:
        return True
    d_curr = date.fromisoformat(calendar[idx]).isocalendar()
    d_prev = date.fromisoformat(calendar[idx - 1]).isocalendar()
    return (d_curr[0], d_curr[1]) != (d_prev[0], d_prev[1])


def compute_signal_and_vol(
    simple_rets: list[float | None],
    log_rets: list[float | None],
    as_of_idx: int,
    lookback: int,
    vol_window: int = VOL_WINDOW,
) -> tuple[int, float] | None:
    """Return `(direction, ann_vol)` using strictly observations `<= as_of_idx`."""
    if as_of_idx < 0:
        return None
    # Collect the most recent `lookback` valid log returns and `vol_window` simple returns <= as_of_idx
    logs: list[float] = []
    simples: list[float] = []
    k = as_of_idx
    need = max(lookback, vol_window)
    while k >= 0 and (len(logs) < lookback or len(simples) < vol_window):
        lr = log_rets[k]
        sr = simple_rets[k]
        if lr is not None and sr is not None:
            if len(logs) < lookback:
                logs.append(lr)
            if len(simples) < vol_window:
                simples.append(sr)
        k -= 1
    if len(logs) < lookback or len(simples) < vol_window:
        return None
    cum_log = sum(logs)
    direction = 1 if cum_log > 0 else (-1 if cum_log < 0 else 0)
    stdev = statistics.stdev(simples) if len(simples) > 1 else 0.0
    ann_vol = max(stdev * math.sqrt(252.0), VOL_FLOOR)
    return direction, ann_vol


def compute_target_notionals(
    equity: float,
    directions: dict[str, int],
    ann_vols: dict[str, float],
    target_vol: float,
) -> dict[str, float]:
    """Inverse-volatility target ruble notionals with single-asset and gross leverage caps."""
    active = [ac for ac, d in directions.items() if d != 0 and ac in ann_vols]
    if not active or equity <= 0:
        return {}
    k_active = len(active)
    raw: dict[str, float] = {}
    for ac in active:
        w = (target_vol / k_active) / ann_vols[ac]
        w = min(w, MAX_SINGLE_WEIGHT)
        raw[ac] = directions[ac] * equity * w
    gross = sum(abs(v) for v in raw.values())
    max_gross = MAX_GROSS_LEVERAGE * equity
    if gross > max_gross and gross > 0:
        scale = max_gross / gross
        raw = {ac: v * scale for ac, v in raw.items()}
    return raw


def simulate_portfolio(
    calendar: list[str],
    rusfar_pct: list[float],
    rf_daily: list[float],
    series_fronts: dict[str, list[dict[str, Any] | None]],
    series_signals: dict[str, tuple[list[float | None], list[float | None]]],
    start_idx: int,
    end_idx: int,
    cost_bps: float,
    strategy_mode: str,
    lookback: int = 60,
    target_vol: float = 0.15,
    initial_capital: float = INITIAL_CAPITAL_RUB,
    integer_contracts: bool = False,
    direction_overrides: dict[str, list[int]] | None = None,
    monthly_pnl: dict | None = None,
) -> dict[str, Any]:
    """Run continuous mark-to-market simulation on `[start_idx, end_idx]` (inclusive)."""
    cost_rate = cost_bps / 10_000.0
    equity = float(initial_capital)
    positions: dict[str, dict[str, Any]] = {}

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
    asset_pnl: dict[str, float] = {ac: 0.0 for ac in series_fronts}
    asset_costs: dict[str, float] = {ac: 0.0 for ac in series_fronts}
    weekly_directions: dict[str, list[int]] = {ac: [] for ac in series_fronts}

    week_idx = -1

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity

        # 1. RUSFAR accrual on free cash from t-1 -> t (skipped on the very first day of the window)
        if t > start_idx:
            gross_prev = sum(abs(p["qty"]) * p["last_close"] * p["last_mult"] for p in positions.values())
            free_cash = max(0.0, eq_prev - MARGIN_RATE * gross_prev)
            rf_inc = free_cash * rf_daily[t]
            equity += rf_inc
            total_rf_income_rub += rf_inc

        rebal = is_new_week(calendar, t, start_idx)
        target_notionals: dict[str, float] = {}

        if rebal:
            rebalance_count += 1
            week_idx += 1
            if strategy_mode == "cta":
                dirs: dict[str, int] = {}
                vols: dict[str, float] = {}
                for ac, (s_rets, l_rets) in series_signals.items():
                    c_today = series_fronts[ac][t]
                    if c_today is None or not is_valid_bar(c_today["by_date"].get(dt)):
                        continue
                    sv = compute_signal_and_vol(s_rets, l_rets, t - 1, lookback)
                    if sv is not None:
                        d, v = sv
                        if direction_overrides is not None and ac in direction_overrides:
                            d = direction_overrides[ac][week_idx]
                        dirs[ac] = d
                        vols[ac] = v
                for ac in series_fronts:
                    weekly_directions[ac].append(dirs.get(ac, 0))
                target_notionals = compute_target_notionals(eq_prev, dirs, vols, target_vol)
            elif strategy_mode == "mix_bh":
                c_mix = series_fronts["MIX"][t]
                if c_mix is not None and is_valid_bar(c_mix["by_date"].get(dt)):
                    target_notionals = {"MIX": eq_prev}
            elif strategy_mode == "ew7_bh":
                avail = [
                    ac for ac, f in series_fronts.items()
                    if f[t] is not None and is_valid_bar(f[t]["by_date"].get(dt))
                ]
                if avail:
                    target_notionals = {ac: eq_prev / len(avail) for ac in avail}
            elif strategy_mode == "rusfar_only":
                target_notionals = {}
            else:
                raise ValueError(f"Unknown strategy_mode: {strategy_mode}")

        # 2. Mark-to-market, rollovers, and rebalance fills at OPEN(t)
        for ac, front_list in series_fronts.items():
            pos = positions.get(ac)
            c_curr = front_list[t]
            row_curr = c_curr["by_date"].get(dt) if c_curr is not None else None
            if c_curr is None or not is_valid_bar(row_curr):
                # Suspended asset (e.g. MIX in March 2022): freeze existing position
                continue
            assert row_curr is not None
            open_curr = float(row_curr["OPEN"])
            close_curr = float(row_curr["CLOSE"])
            mult_curr = row_multiplier(row_curr)

            rolled = pos is not None and pos["secid"] != c_curr["secid"]

            if not rebal and not rolled:
                if pos is not None:
                    vm = pos["qty"] * (close_curr - pos["last_close"]) * mult_curr
                    equity += vm
                    asset_pnl[ac] += vm
                    pos["last_close"] = close_curr
                    pos["last_mult"] = mult_curr
                continue

            # Compute gap VM on existing position up to OPEN(t)
            old_qty = pos["qty"] if pos is not None else 0.0
            if pos is not None:
                if rolled:
                    old_contract = pos["contract"]
                    row_old = old_contract["by_date"].get(dt)
                    if not is_valid_bar(row_old):
                        raise RuntimeError(f"Missing outgoing bar for rollover {ac} {pos['secid']} on {dt}")
                    assert row_old is not None
                    open_old = float(row_old["OPEN"])
                    mult_old = row_multiplier(row_old)
                    vm_gap = old_qty * (open_old - pos["last_close"]) * mult_old
                    old_notional_at_open = old_qty * open_old * mult_old
                else:
                    vm_gap = old_qty * (open_curr - pos["last_close"]) * mult_curr
                    old_notional_at_open = old_qty * open_curr * mult_curr
            else:
                vm_gap = 0.0
                old_notional_at_open = 0.0

            # Target quantity in current contract at OPEN(t)
            if rebal:
                t_notional = target_notionals.get(ac, 0.0)
                raw_qty = t_notional / (open_curr * mult_curr) if t_notional != 0.0 else 0.0
            else:
                # Rollover only: preserve exact ruble notional
                raw_qty = old_notional_at_open / (open_curr * mult_curr)

            new_qty = float(round(raw_qty)) if integer_contracts else raw_qty

            # Costs
            if rolled:
                rollover_trades += 1
                turn = abs(old_notional_at_open) + abs(new_qty * open_curr * mult_curr)
            else:
                turn = abs((new_qty - old_qty) * open_curr * mult_curr)
            cost = turn * cost_rate
            total_turnover_rub += turn
            total_costs_rub += cost
            asset_costs[ac] += cost

            # Count direction flips / closes on rebalance
            if rebal:
                old_sign = 1 if old_qty > 0 else (-1 if old_qty < 0 else 0)
                new_sign = 1 if new_qty > 0 else (-1 if new_qty < 0 else 0)
                if old_sign != new_sign and (old_sign != 0 or new_sign != 0):
                    direction_changes += 1

            # Intraday VM from OPEN(t) to CLOSE(t)
            vm_intra = new_qty * (close_curr - open_curr) * mult_curr
            net_asset = vm_gap + vm_intra - cost
            equity += net_asset
            asset_pnl[ac] += net_asset

            if new_qty == 0.0:
                positions.pop(ac, None)
            else:
                positions[ac] = {
                    "secid": c_curr["secid"],
                    "contract": c_curr,
                    "qty": new_qty,
                    "last_close": close_curr,
                    "last_mult": mult_curr,
                }

        # 3. End-of-day stats and margin check
        gross_end = sum(abs(p["qty"]) * p["last_close"] * p["last_mult"] for p in positions.values())
        lev = gross_end / equity if equity > 0 else float("inf")
        margin_req = MARGIN_RATE * gross_end
        free_pct = ((equity - margin_req) / equity * 100.0) if equity > 0 else -100.0
        if free_pct < min_free_margin_pct:
            min_free_margin_pct = free_pct
        if equity <= margin_req:
            margin_breaches += 1

        day_ret = (equity / eq_prev - 1.0) if eq_prev > 0 else 0.0
        dates_out.append(dt)
        equities.append(equity)
        daily_returns.append(day_ret)
        rf_returns.append(0.0 if t == start_idx else rf_daily[t])
        gross_leverages.append(lev)
        if monthly_pnl is not None:
            monthly_pnl[dt[:7]] = asset_pnl.copy()

    metrics = compute_performance_metrics(dates_out, equities, daily_returns, rf_returns, initial_capital)
    metrics.update({
        "rebalanceCount": rebalance_count,
        "directionChanges": direction_changes,
        "rolloverTrades": rollover_trades,
        "totalTurnoverRub": round(total_turnover_rub, 2),
        "totalCostsRub": round(total_costs_rub, 2),
        "totalRfIncomeRub": round(total_rf_income_rub, 2),
        "avgGrossLeverage": round(statistics.mean(gross_leverages), 4) if gross_leverages else 0.0,
        "maxGrossLeverage": round(max(gross_leverages), 4) if gross_leverages else 0.0,
        "minFreeMarginPct": round(min_free_margin_pct, 4),
        "marginBreaches": margin_breaches,
        "assetNetPnlRub": {ac: round(v, 2) for ac, v in asset_pnl.items()},
        "assetCostsRub": {ac: round(v, 2) for ac, v in asset_costs.items()},
    })
    return {
        "metrics": metrics,
        "dates": dates_out,
        "equities": equities,
        "dailyReturns": daily_returns,
        "rfReturns": rf_returns,
        "weeklyDirections": weekly_directions,
    }


def compute_performance_metrics(
    dates: list[str],
    equities: list[float],
    daily_returns: list[float],
    rf_returns: list[float],
    initial_capital: float,
) -> dict[str, Any]:
    if not equities:
        return {}
    final_eq = equities[-1]
    total_ret = final_eq / initial_capital - 1.0
    cal_days = max(1, (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days)
    cagr = (final_eq / initial_capital) ** (365.0 / cal_days) - 1.0 if final_eq > 0 else -1.0

    # Max drawdown
    peak = initial_capital
    max_dd = 0.0
    for eq in equities:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak > 0 else 1.0
        if dd > max_dd:
            max_dd = dd

    # Excess daily returns over RUSFAR (skip day 0 where rf=0 and entry happens)
    excess = [r - rf for r, rf in zip(daily_returns, rf_returns)]
    mean_ex = statistics.mean(excess)
    std_ex = statistics.stdev(excess) if len(excess) > 1 else 0.0
    sharpe_ex = (mean_ex / std_ex * math.sqrt(252.0)) if std_ex > 0 else 0.0
    ann_vol = (statistics.stdev(daily_returns) * math.sqrt(252.0)) if len(daily_returns) > 1 else 0.0

    # Compound RUSFAR return over same window
    rf_eq = 1.0
    for rf in rf_returns:
        rf_eq *= 1.0 + rf
    rf_total_ret = rf_eq - 1.0

    # Weekly tail analysis (group daily returns by ISO week)
    week_buckets: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for dt, r, rf in zip(dates, daily_returns, rf_returns):
        wk = date.fromisoformat(dt).isocalendar()[:2]
        week_buckets.setdefault(wk, []).append((r, rf))

    week_ex_list: list[tuple[tuple[int, int], float, float]] = []
    for wk, pairs in week_buckets.items():
        wr = 1.0
        wrf = 1.0
        for r, rf in pairs:
            wr *= 1.0 + r
            wrf *= 1.0 + rf
        week_ex_list.append((wk, wr - 1.0, wrf - 1.0))

    k_top = max(1, math.ceil(0.05 * len(week_ex_list)))
    ranked = sorted(week_ex_list, key=lambda x: x[1] - x[2], reverse=True)
    top_weeks = {wk for wk, _, _ in ranked[:k_top]}
    eq_ex_top = 1.0
    for wk, wr, wrf in week_ex_list:
        eq_ex_top *= 1.0 + (wrf if wk in top_weeks else wr)
    ret_without_top5_pct = (eq_ex_top - 1.0) * 100.0
    excess_without_top5_pct = ((eq_ex_top - 1.0) - rf_total_ret) * 100.0

    return {
        "finalEquityRub": round(final_eq, 2),
        "totalReturnPct": round(total_ret * 100.0, 4),
        "rfTotalReturnPct": round(rf_total_ret * 100.0, 4),
        "excessReturnPct": round((total_ret - rf_total_ret) * 100.0, 4),
        "cagrPct": round(cagr * 100.0, 4),
        "annVolPct": round(ann_vol * 100.0, 4),
        "maxDrawdownPct": round(max_dd * 100.0, 4),
        "excessSharpe": round(sharpe_ex, 4),
        "meanDailyExcessBps": round(mean_ex * 10_000.0, 4),
        "weeksCount": len(week_ex_list),
        "top5PctWeeksCount": k_top,
        "returnWithoutTop5PctWeeks": round(ret_without_top5_pct, 4),
        "excessWithoutTop5PctWeeks": round(excess_without_top5_pct, 4),
    }


def block_bootstrap_ci(
    dates: list[str],
    diff_returns: list[float],
    repeats: int = BOOTSTRAP_REPEATS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, Any]:
    """Calendar-month block bootstrap 90% CI for mean daily return difference (in bps/day)."""
    blocks_by_month: dict[str, list[float]] = {}
    for dt, d in zip(dates, diff_returns):
        blocks_by_month.setdefault(dt[:7], []).append(d)
    blocks = list(blocks_by_month.values())
    m = len(blocks)
    if m == 0:
        return {"months": 0, "meanBps": 0.0, "ci90LowBps": 0.0, "ci90HighBps": 0.0}

    block_sums = [sum(b) for b in blocks]
    block_lens = [len(b) for b in blocks]
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(repeats):
        s = 0.0
        n = 0
        for _ in range(m):
            idx = rng.randrange(m)
            s += block_sums[idx]
            n += block_lens[idx]
        means.append((s / n) * 10_000.0)
    means.sort()
    p05 = percentile(means, 0.05)
    p95 = percentile(means, 0.95)
    obs = statistics.mean(diff_returns) * 10_000.0
    return {
        "months": m,
        "meanBps": round(obs, 4),
        "ci90LowBps": round(p05 if p05 is not None else 0.0, 4),
        "ci90HighBps": round(p95 if p95 is not None else 0.0, 4),
    }


def randomize_sign_blocks(weekly_dirs: dict[str, list[int]], seed: int) -> dict[str, list[int]]:
    """Preserve exact holding-period block lengths per asset while randomizing order and starting sign."""
    rng = random.Random(seed)
    out: dict[str, list[int]] = {}
    for ac, seq in weekly_dirs.items():
        # Split into contiguous blocks of identical sign
        blocks: list[tuple[int, int]] = []  # (is_nonzero, length)
        i = 0
        while i < len(seq):
            j = i + 1
            while j < len(seq) and seq[j] == seq[i]:
                j += 1
            blocks.append((0 if seq[i] == 0 else 1, j - i))
            i = j
        # Keep zero-prefix/zeros in place, shuffle nonzero block lengths and alternate random starting sign
        nz_lengths = [ln for nz, ln in blocks if nz == 1]
        rng.shuffle(nz_lengths)
        sign = rng.choice([-1, 1])
        rebuilt: list[int] = []
        nz_iter = iter(nz_lengths)
        for nz, ln in blocks:
            if nz == 0:
                rebuilt.extend([0] * ln)
            else:
                rebuilt.extend([sign] * next(nz_iter))
                sign = -sign
        out[ac] = rebuilt
    return out


def run_h13a(data_dir: Path) -> dict[str, Any]:
    benchmarks = json.loads((data_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps = json.loads((data_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((data_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in DATED_SERIES
    }

    calendar = build_forts_calendar(series_data, perps)
    rusfar_pct = build_rusfar_series(benchmarks, calendar)
    rf_daily = compute_rf_daily_returns(calendar, rusfar_pct)

    series_fronts: dict[str, list[dict[str, Any] | None]] = {}
    series_signals: dict[str, tuple[list[float | None], list[float | None]]] = {}
    for ac in DATED_SERIES:
        front, _ = build_front_schedule(series_data[ac], calendar)
        series_fronts[ac] = front
        series_signals[ac] = build_signal_series(front, calendar)

    holdout_idx = next(i for i, d in enumerate(calendar) if d >= HOLDOUT_START)
    dev_end_idx = holdout_idx - 1
    end_idx = len(calendar) - 1

    # 1. Dev grid search (9 configs, strictly on 2020-01-03..2023-12-31)
    dev_grid: list[dict[str, Any]] = []
    for L in LOOKBACK_GRID:
        for tv in TARGET_VOL_GRID:
            res_stress = simulate_portfolio(
                calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
                start_idx=0, end_idx=dev_end_idx, cost_bps=STRESS_COST_BPS,
                strategy_mode="cta", lookback=L, target_vol=tv,
            )
            res_base = simulate_portfolio(
                calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
                start_idx=0, end_idx=dev_end_idx, cost_bps=BASE_COST_BPS,
                strategy_mode="cta", lookback=L, target_vol=tv,
            )
            dev_grid.append({
                "lookback": L,
                "targetVol": tv,
                "base": res_base["metrics"],
                "stress": res_stress["metrics"],
            })

    best_dev = max(dev_grid, key=lambda x: x["stress"]["excessSharpe"])
    best_L = best_dev["lookback"]
    best_tv = best_dev["targetVol"]

    # 2. One-shot holdout evaluation (2024-01-01..2026-11-30)
    ho_base = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=BASE_COST_BPS,
        strategy_mode="cta", lookback=best_L, target_vol=best_tv,
    )
    ho_stress = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="cta", lookback=best_L, target_vol=best_tv,
    )

    # Integer-contract checks on 10M RUB and 1M RUB
    ho_int_10m = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="cta", lookback=best_L, target_vol=best_tv,
        initial_capital=10_000_000.0, integer_contracts=True,
    )
    ho_int_1m = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="cta", lookback=best_L, target_vol=best_tv,
        initial_capital=1_000_000.0, integer_contracts=True,
    )

    # 3. Benchmarks on holdout (at stress cost 6 bps for fair comparison)
    bm_rusfar = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="rusfar_only",
    )
    bm_mix = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="mix_bh",
    )
    bm_ew7 = simulate_portfolio(
        calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
        start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
        strategy_mode="ew7_bh",
    )

    # 4. Neighbor grid check on holdout (Criterion 6)
    l_idx = LOOKBACK_GRID.index(best_L)
    tv_idx = TARGET_VOL_GRID.index(best_tv)
    neighbor_pairs: list[tuple[int, float]] = []
    for dl in (-1, 1):
        if 0 <= l_idx + dl < len(LOOKBACK_GRID):
            neighbor_pairs.append((LOOKBACK_GRID[l_idx + dl], best_tv))
    for dtv in (-1, 1):
        if 0 <= tv_idx + dtv < len(TARGET_VOL_GRID):
            neighbor_pairs.append((best_L, TARGET_VOL_GRID[tv_idx + dtv]))

    neighbors: list[dict[str, Any]] = []
    for nL, ntv in neighbor_pairs:
        n_res = simulate_portfolio(
            calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
            start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
            strategy_mode="cta", lookback=nL, target_vol=ntv,
        )
        neighbors.append({"lookback": nL, "targetVol": ntv, "stress": n_res["metrics"]})

    # 5. Block bootstrap 90% CIs (10,000 repeats, calendar month blocks)
    ho_dates = ho_stress["dates"]
    r_cand = ho_stress["dailyReturns"]
    r_rf = bm_rusfar["dailyReturns"]
    r_mix = bm_mix["dailyReturns"]
    r_ew7 = bm_ew7["dailyReturns"]

    boot_vs_rf = block_bootstrap_ci(ho_dates, [a - b for a, b in zip(r_cand, r_rf)])
    boot_vs_mix = block_bootstrap_ci(ho_dates, [a - b for a, b in zip(r_cand, r_mix)])
    boot_vs_ew7 = block_bootstrap_ci(ho_dates, [a - b for a, b in zip(r_cand, r_ew7)])

    # 6. Random controls (200 seeds, exact matched holding-period block lengths per asset)
    rand_returns: list[float] = []
    rand_excess: list[float] = []
    for seed in range(1, RANDOM_RUNS + 1):
        overrides = randomize_sign_blocks(ho_stress["weeklyDirections"], seed)
        r_sim = simulate_portfolio(
            calendar, rusfar_pct, rf_daily, series_fronts, series_signals,
            start_idx=holdout_idx, end_idx=end_idx, cost_bps=STRESS_COST_BPS,
            strategy_mode="cta", lookback=best_L, target_vol=best_tv,
            direction_overrides=overrides,
        )
        rand_returns.append(r_sim["metrics"]["totalReturnPct"])
        rand_excess.append(r_sim["metrics"]["excessReturnPct"])

    cand_ret = ho_stress["metrics"]["totalReturnPct"]
    rand_p95 = percentile(rand_returns, 0.95)
    rand_median = statistics.median(rand_returns)
    rand_better = sum(1 for v in rand_returns if v >= cand_ret)

    # 7. Go/no-go criteria evaluation (strictly per docs/research/h13a-protocol.md)
    m_cand = ho_stress["metrics"]
    m_mix = bm_mix["metrics"]
    m_ew7 = bm_ew7["metrics"]

    def sharpe_beats(bm: dict[str, Any]) -> bool:
        if m_cand["excessSharpe"] >= bm["excessSharpe"]:
            return True
        return (
            m_cand["excessSharpe"] >= bm["excessSharpe"] - 0.1
            and m_cand["maxDrawdownPct"] <= bm["maxDrawdownPct"] * (2.0 / 3.0)
        )

    criteria = {
        "c1_positiveExcessInStress": m_cand["excessReturnPct"] > 0.0,
        "c2_bootstrap90LowGtZeroVsRusfar": boot_vs_rf["ci90LowBps"] > 0.0,
        "c3_sharpeVsMix": sharpe_beats(m_mix),
        "c3_sharpeVsEw7": sharpe_beats(m_ew7),
        "c4_beatsRandomP95": rand_p95 is not None and cand_ret > rand_p95,
        "c5_activity": m_cand["rebalanceCount"] >= 36 and m_cand["directionChanges"] >= 100,
        "c6_neighborsPositiveExcess": all(n["stress"]["excessReturnPct"] > 0.0 for n in neighbors),
        "c7_noMarginBreach": m_cand["marginBreaches"] == 0,
    }
    decision = "go" if all(criteria.values()) else "no-go"

    return {
        "protocol": "docs/research/h13a-protocol.md",
        "configsTestedDev": len(dev_grid),
        "selectedConfig": {"lookback": best_L, "targetVol": best_tv},
        "periods": {
            "dev": {"start": calendar[0], "end": calendar[dev_end_idx], "tradingDays": dev_end_idx + 1},
            "holdout": {"start": calendar[holdout_idx], "end": calendar[end_idx], "tradingDays": end_idx - holdout_idx + 1},
        },
        "devGrid": dev_grid,
        "holdout": {
            "candidateBase": ho_base["metrics"],
            "candidateStress": ho_stress["metrics"],
            "integerContracts10mStress": ho_int_10m["metrics"],
            "integerContracts1mStress": ho_int_1m["metrics"],
            "benchmarksStress": {
                "RUSFAR": bm_rusfar["metrics"],
                "MIX_BH": bm_mix["metrics"],
                "EW7_BH": bm_ew7["metrics"],
            },
            "neighborsStress": neighbors,
            "bootstrap90": {
                "vsRusfar": boot_vs_rf,
                "vsMix": boot_vs_mix,
                "vsEw7": boot_vs_ew7,
            },
            "randomControl": {
                "runs": RANDOM_RUNS,
                "medianTotalReturnPct": round(rand_median, 4),
                "p95TotalReturnPct": round(rand_p95 if rand_p95 is not None else 0.0, 4),
                "medianExcessReturnPct": round(statistics.median(rand_excess), 4),
                "p95ExcessReturnPct": round(percentile(rand_excess, 0.95) or 0.0, 4),
                "betterOrEqualCount": rand_better,
            },
        },
        "criteria": criteria,
        "decision": decision,
    }


def main() -> None:
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h13a-results.json")
    result = run_h13a(data_dir)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sel = result["selectedConfig"]
    ho = result["holdout"]["candidateStress"]
    rf = result["holdout"]["benchmarksStress"]["RUSFAR"]
    print(f"H13a written to {out_path}")
    print(
        f"Selected on dev: L={sel['lookback']} targetVol={sel['targetVol']} | "
        f"Holdout stress: total={ho['totalReturnPct']}% vs RUSFAR={rf['totalReturnPct']}% "
        f"(excess={ho['excessReturnPct']}%, excessSharpe={ho['excessSharpe']}, maxDD={ho['maxDrawdownPct']}%) | "
        f"DECISION={result['decision'].upper()}"
    )


if __name__ == "__main__":
    main()
