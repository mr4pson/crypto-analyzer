"""H13b: Multi-horizon CTA ensemble on MOEX FORTS — independent unseen 2014-2019
validation + 2024-2026 main-session (10:10 MSK) execution realism audit.

Strictly follows the preregistered protocol in `docs/research/h13b-protocol.md`:
- Part 1 (primary go/no-go): unseen 2014-01-06..2019-12-31 across 5 FORTS series
  (BR, GOLD, SILV, Si, MIX) vs MOEXREPO, MIX B&H, EW5 B&H, and 200 matched-block random runs.
  ZERO parameter search or optimization on 2014-2019.
- Part 2 (secondary diagnostic): same fixed ensemble on frozen 2024-2026 (`tmp/h13/`)
  plus exact 10:10 MSK main-session vs morning OPEN execution comparison.
- Part 3 (realism sensitivities): integer contracts (10M / 1M / 500k RUB),
  85% / 90% collateral efficiency (LQDT/TMON drag), and 13% annual RF NDFL tax.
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
    MULTIPLIER_TOLERANCE,
    build_forts_calendar,
    build_front_schedule,
    calendar_gaps,
    contract_roll_index,
    implied_multipliers,
    is_finite_num,
    is_pos_finite,
    is_valid_bar,
    percentile,
    row_to_dict,
)
from h13_data import DATED_SERIES as H13_DATED_SERIES
from h13a import (
    BASE_COST_BPS,
    BOOTSTRAP_REPEATS,
    INITIAL_CAPITAL_RUB,
    MARGIN_RATE,
    MAX_GROSS_LEVERAGE,
    MAX_SINGLE_WEIGHT,
    RANDOM_RUNS,
    STRESS_COST_BPS,
    VOL_FLOOR,
    VOL_WINDOW,
    block_bootstrap_ci,
    build_rusfar_series,
    build_signal_series,
    compute_performance_metrics,
    compute_rf_daily_returns,
    is_new_week,
    row_multiplier,
)
from h13b_data import END_DATE, EVAL_START_DATE, H13B_SERIES, WARMUP_START_DATE

PRIMARY_LOOKBACKS: tuple[int, ...] = (20, 40, 60, 120)
PRIMARY_TARGET_VOL = 0.20
BOOTSTRAP_SEED_H13B = 20261217

PERTURBATIONS: list[dict[str, Any]] = [
    {"name": "tv_0.15", "lookbacks": (20, 40, 60, 120), "targetVol": 0.15},
    {"name": "tv_0.25", "lookbacks": (20, 40, 60, 120), "targetVol": 0.25},
    {"name": "drop_20", "lookbacks": (40, 60, 120), "targetVol": 0.20},
    {"name": "drop_40", "lookbacks": (20, 60, 120), "targetVol": 0.20},
    {"name": "drop_60", "lookbacks": (20, 40, 120), "targetVol": 0.20},
    {"name": "drop_120", "lookbacks": (20, 40, 60), "targetVol": 0.20},
]


def build_h13b_calendar(series_data: dict[str, list[dict[str, Any]]]) -> list[str]:
    dates: set[str] = set()
    for contracts in series_data.values():
        for c in contracts:
            col = {name: i for i, name in enumerate(c["columns"])}
            dt_i = col.get("TRADEDATE")
            vol_i = col.get("VOLUME")
            if dt_i is None or vol_i is None:
                continue
            for raw in c["data"]:
                dt = raw[dt_i]
                if dt and WARMUP_START_DATE <= dt <= END_DATE and is_pos_finite(raw[vol_i]):
                    dates.add(dt)
    return sorted(dates)


def build_front_schedule_h13b(
    contracts: list[dict[str, Any]],
    calendar: list[str],
    min_start: str = WARMUP_START_DATE,
) -> tuple[list[dict[str, Any] | None], list[dict[str, Any]]]:
    """Select front contract with rollover 2 days before effective LSTTRADE."""
    enriched = []
    for c in contracts:
        lst = c.get("effectiveLsttrade") or c.get("description", {}).get("LSTTRADE")
        if not lst or lst < min_start:
            continue
        r_idx = contract_roll_index(lst, calendar)
        if r_idx is None:
            continue
        by_date = {r["TRADEDATE"]: r for r in (row_to_dict(c["columns"], raw) for raw in c["data"])}
        active_dates = sorted(d for d, r in by_date.items() if is_pos_finite(r.get("VOLUME")))
        if not active_dates:
            continue
        enriched.append({
            "secid": c["secid"],
            "lsttrade": lst,
            "lsttrade_source": c.get("lsttradeSource", "description"),
            "roll_idx": r_idx,
            "first_active": active_dates[0],
            "by_date": by_date,
        })
    enriched.sort(key=lambda x: (x["lsttrade"], x["secid"]))

    daily_front: list[dict[str, Any] | None] = []
    roll_events: list[dict[str, Any]] = []
    prev_contract: dict[str, Any] | None = None

    for idx, dt in enumerate(calendar):
        chosen: dict[str, Any] | None = None
        for c in enriched:
            if c["roll_idx"] > idx and c["first_active"] <= dt:
                chosen = c
                break
        daily_front.append(chosen)
        if prev_contract is not None and chosen is not None and chosen["secid"] != prev_contract["secid"]:
            roll_events.append({
                "date": dt,
                "outgoing": prev_contract["secid"],
                "outgoingLsttrade": prev_contract["lsttrade"],
                "incoming": chosen["secid"],
                "incomingLsttrade": chosen["lsttrade"],
                "outgoingValid": is_valid_bar(prev_contract["by_date"].get(dt)),
                "incomingValid": is_valid_bar(chosen["by_date"].get(dt)),
            })
        if chosen is not None:
            prev_contract = chosen
    return daily_front, roll_events


def build_rate_series(benchmark_block: dict[str, Any], calendar: list[str]) -> tuple[list[float], dict[str, Any]]:
    """Carry forward latest published annual rate (%) onto every FORTS trading day."""
    cols = benchmark_block["columns"]
    rows = [row_to_dict(cols, r) for r in benchmark_block["data"]]
    by_date = {
        str(r["TRADEDATE"]): float(r["CLOSE"])
        for r in rows
        if r.get("TRADEDATE") and is_finite_num(r.get("CLOSE")) and float(r["CLOSE"]) >= 0
    }
    sorted_dates = sorted(by_date.keys())
    if not sorted_dates:
        raise ValueError("Rate benchmark is empty")

    # Find initial rate at or before calendar[0]
    first_dt = calendar[0]
    prior = [d for d in sorted_dates if d <= first_dt]
    last_rate = by_date[prior[-1]] if prior else by_date[sorted_dates[0]]

    out: list[float] = []
    exact_hits_eval = 0
    eval_days = 0
    for dt in calendar:
        if dt in by_date:
            last_rate = by_date[dt]
        out.append(last_rate)
        if dt >= EVAL_START_DATE:
            eval_days += 1
            if dt in by_date:
                exact_hits_eval += 1
    meta = {
        "firstDate": sorted_dates[0],
        "lastDate": sorted_dates[-1],
        "totalPublishedDays": len(sorted_dates),
        "evalExactMatchDays": exact_hits_eval,
        "evalTotalDays": eval_days,
        "evalCoveragePct": round(100.0 * exact_hits_eval / max(1, eval_days), 2),
    }
    return out, meta


def audit_moexrepo_vs_rusfar(benchmarks: dict[str, Any]) -> dict[str, Any]:
    def to_map(block: dict[str, Any]) -> dict[str, float]:
        cols = block["columns"]
        out: dict[str, float] = {}
        for raw in block["data"]:
            r = row_to_dict(cols, raw)
            if r.get("TRADEDATE") and is_finite_num(r.get("CLOSE")):
                out[str(r["TRADEDATE"])] = float(r["CLOSE"])
        return out

    repo = to_map(benchmarks["MOEXREPO"])
    rusfar = to_map(benchmarks["RUSFAR_OVERLAP"])
    common = sorted(set(repo.keys()) & set(rusfar.keys()))
    diffs_bps = [(repo[d] - rusfar[d]) * 100.0 for d in common]
    abs_diffs_bps = [abs(x) for x in diffs_bps]
    return {
        "overlapDays": len(common),
        "firstOverlap": common[0] if common else None,
        "lastOverlap": common[-1] if common else None,
        "meanDiffBps": round(statistics.mean(diffs_bps), 2) if diffs_bps else None,
        "medianAbsDiffBps": round(statistics.median(abs_diffs_bps), 2) if abs_diffs_bps else None,
        "p95AbsDiffBps": round(percentile(abs_diffs_bps, 0.95) or 0.0, 2) if abs_diffs_bps else None,
    }


def audit_2014_2019_data(
    series_data: dict[str, list[dict[str, Any]]],
    series_fronts: dict[str, list[dict[str, Any] | None]],
    series_rolls: dict[str, list[dict[str, Any]]],
    calendar: list[str],
    spot_checks: list[dict[str, Any]],
) -> dict[str, Any]:
    eval_indices = [i for i, d in enumerate(calendar) if EVAL_START_DATE <= d <= END_DATE]
    fetched_secids: dict[str, set[str]] = {}
    for ac, contracts in series_data.items():
        s = set()
        for c in contracts:
            s.add(c["secid"])
            if c.get("mergedPlain") and "_" in c["secid"]:
                s.add(c["secid"].split("_", 1)[0])
        fetched_secids[ac] = s

    spot_missing: list[dict[str, Any]] = []
    for sc in spot_checks:
        for ac, secids in sc.get("foundOutrights", {}).items():
            for sec in secids:
                if sec not in fetched_secids.get(ac, set()):
                    spot_missing.append({"date": sc["date"], "assetCode": ac, "secid": sec})

    per_series: dict[str, Any] = {}
    all_pass = True
    for ac, contracts in series_data.items():
        front = series_fronts[ac]
        valid_days = 0
        mult_days = 0
        mult_both = 0
        mult_agree = 0
        values_rub: list[float] = []
        valid_dates: list[str] = []
        for idx in eval_indices:
            dt = calendar[idx]
            c = front[idx]
            row = c["by_date"].get(dt) if c is not None else None
            if is_valid_bar(row):
                assert row is not None
                valid_days += 1
                valid_dates.append(dt)
                values_rub.append(float(row["VALUE"]))
                m_oi, m_val = implied_multipliers(row)
                if m_oi is not None or m_val is not None:
                    mult_days += 1
                if m_oi is not None and m_val is not None:
                    mult_both += 1
                    if abs(m_oi - m_val) / m_oi <= MULTIPLIER_TOLERANCE:
                        mult_agree += 1
        eval_rolls = [r for r in series_rolls[ac] if EVAL_START_DATE <= r["date"] <= END_DATE]
        valid_rolls = sum(1 for r in eval_rolls if r["outgoingValid"] and r["incomingValid"])
        cov_pct = 100.0 * valid_days / max(1, len(eval_indices))
        roll_pct = 100.0 * valid_rolls / len(eval_rolls) if eval_rolls else 100.0
        mult_cov_pct = 100.0 * mult_days / max(1, valid_days)
        mult_agree_pct = 100.0 * mult_agree / max(1, mult_both) if mult_both else 100.0
        fallbacks = sum(1 for c in contracts if c.get("lsttradeSource") != "description")
        med_val = statistics.median(values_rub) if values_rub else 0.0
        p10_val = percentile(values_rub, 0.10) or 0.0
        series_ok = cov_pct >= 99.0 and roll_pct >= 98.0 and mult_cov_pct >= 99.0
        if not series_ok:
            all_pass = False
        per_series[ac] = {
            "contracts": len(contracts),
            "lsttradeFallbacks": fallbacks,
            "evalValidDays": valid_days,
            "evalTotalDays": len(eval_indices),
            "coveragePct": round(cov_pct, 2),
            "evalRollovers": len(eval_rolls),
            "validRollovers": valid_rolls,
            "rolloverPct": round(roll_pct, 2),
            "multiplierCoveragePct": round(mult_cov_pct, 2),
            "multiplierAgreementPct": round(mult_agree_pct, 2),
            "medianDailyValueMlnRub": round(med_val / 1e6, 1),
            "p10DailyValueMlnRub": round(p10_val / 1e6, 1),
            "gaps6PlusDays": calendar_gaps(valid_dates, 6),
            "passQuality": series_ok,
        }
    return {
        "evalDays": len(eval_indices),
        "spotCheckMissing": spot_missing,
        "allSeriesPass": all_pass and len(spot_missing) == 0,
        "series": per_series,
    }


def compute_ensemble_signal_and_vol(
    simple_rets: list[float | None],
    log_rets: list[float | None],
    as_of_idx: int,
    lookbacks: tuple[int, ...] = PRIMARY_LOOKBACKS,
    vol_window: int = VOL_WINDOW,
) -> tuple[float, float] | None:
    """Return `(conviction, ann_vol)` using strictly observations `<= as_of_idx`.

    `conviction` is the equal-weighted average of `sign(cum_log_ret_L)` over `lookbacks`,
    lying in `[-1.0, +1.0]`.
    """
    if as_of_idx < 0 or not lookbacks:
        return None
    max_lb = max(lookbacks)
    logs: list[float] = []
    simples: list[float] = []
    k = as_of_idx
    while k >= 0 and (len(logs) < max_lb or len(simples) < vol_window):
        lr = log_rets[k]
        sr = simple_rets[k]
        if lr is not None and sr is not None:
            if len(logs) < max_lb:
                logs.append(lr)
            if len(simples) < vol_window:
                simples.append(sr)
        k -= 1
    if len(logs) < max_lb or len(simples) < vol_window:
        return None

    signs: list[int] = []
    for lb in lookbacks:
        cum = sum(logs[:lb])
        signs.append(1 if cum > 0 else (-1 if cum < 0 else 0))
    conviction = sum(signs) / len(lookbacks)
    stdev = statistics.stdev(simples) if len(simples) > 1 else 0.0
    ann_vol = max(stdev * math.sqrt(252.0), VOL_FLOOR)
    return conviction, ann_vol


def compute_ensemble_target_notionals(
    equity: float,
    convictions: dict[str, float],
    ann_vols: dict[str, float],
    target_vol: float,
) -> dict[str, float]:
    """Inverse-volatility target ruble notionals scaled by ensemble conviction `c_i`.

    Divides risk budget by `K_eligible` (all eligible assets with signal + vol, including
    those with `c_i == 0`), so conflicting timeframes naturally go flat without inflating
    the leverage of other assets.
    """
    eligible = [ac for ac in convictions if ac in ann_vols]
    if not eligible or equity <= 0:
        return {}
    k_eligible = len(eligible)
    raw: dict[str, float] = {}
    cap_single = MAX_SINGLE_WEIGHT * equity
    for ac in eligible:
        c_i = convictions[ac]
        if c_i == 0.0:
            raw[ac] = 0.0
            continue
        notional = c_i * (equity * target_vol / k_eligible) / ann_vols[ac]
        notional = max(-cap_single, min(cap_single, notional))
        raw[ac] = notional
    gross = sum(abs(v) for v in raw.values())
    max_gross = MAX_GROSS_LEVERAGE * equity
    if gross > max_gross and gross > 0:
        scale = max_gross / gross
        raw = {ac: v * scale for ac, v in raw.items()}
    return raw


def simulate_ensemble(
    calendar: list[str],
    rf_daily: list[float],
    series_fronts: dict[str, list[dict[str, Any] | None]],
    series_signals: dict[str, tuple[list[float | None], list[float | None]]],
    start_idx: int,
    end_idx: int,
    cost_bps: float,
    strategy_mode: str,
    lookbacks: tuple[int, ...] = PRIMARY_LOOKBACKS,
    target_vol: float = PRIMARY_TARGET_VOL,
    initial_capital: float = INITIAL_CAPITAL_RUB,
    integer_contracts: bool = False,
    conviction_overrides: dict[str, list[float]] | None = None,
    collateral_eff: float = 1.0,
    exec_price_overrides: dict[tuple[str, str], float] | None = None,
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
    conviction_changes = 0
    rollover_trades = 0
    total_turnover_rub = 0.0
    total_costs_rub = 0.0
    total_rf_income_rub = 0.0
    asset_pnl: dict[str, float] = {ac: 0.0 for ac in series_fronts}
    asset_costs: dict[str, float] = {ac: 0.0 for ac in series_fronts}
    weekly_convictions: dict[str, list[float]] = {ac: [] for ac in series_fronts}
    prev_conviction: dict[str, float] = {ac: 0.0 for ac in series_fronts}
    exec_override_hits = 0
    exec_override_misses = 0

    week_idx = -1

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity

        # 1. Risk-free accrual on free cash from t-1 -> t
        if t > start_idx:
            gross_prev = sum(abs(p["qty"]) * p["last_close"] * p["last_mult"] for p in positions.values())
            free_cash = max(0.0, eq_prev - MARGIN_RATE * gross_prev)
            rf_inc = free_cash * collateral_eff * rf_daily[t]
            equity += rf_inc
            total_rf_income_rub += rf_inc

        rebal = is_new_week(calendar, t, start_idx)
        target_notionals: dict[str, float] = {}

        if rebal:
            rebalance_count += 1
            week_idx += 1
            if strategy_mode == "cta_ensemble":
                convs: dict[str, float] = {}
                vols: dict[str, float] = {}
                for ac, (s_rets, l_rets) in series_signals.items():
                    c_today = series_fronts[ac][t]
                    if c_today is None or not is_valid_bar(c_today["by_date"].get(dt)):
                        continue
                    sv = compute_ensemble_signal_and_vol(s_rets, l_rets, t - 1, lookbacks)
                    if sv is not None:
                        c_val, v_val = sv
                        if conviction_overrides is not None and ac in conviction_overrides:
                            c_val = conviction_overrides[ac][week_idx]
                        convs[ac] = c_val
                        vols[ac] = v_val
                for ac in series_fronts:
                    c_now = convs.get(ac, 0.0)
                    weekly_convictions[ac].append(c_now)
                    if c_now != prev_conviction[ac]:
                        conviction_changes += 1
                    prev_conviction[ac] = c_now
                target_notionals = compute_ensemble_target_notionals(eq_prev, convs, vols, target_vol)
            elif strategy_mode == "mix_bh":
                c_mix = series_fronts["MIX"][t]
                if c_mix is not None and is_valid_bar(c_mix["by_date"].get(dt)):
                    target_notionals = {"MIX": eq_prev}
            elif strategy_mode == "ew_bh":
                avail = [
                    ac for ac, f in series_fronts.items()
                    if f[t] is not None and is_valid_bar(f[t]["by_date"].get(dt))
                ]
                if avail:
                    target_notionals = {ac: eq_prev / len(avail) for ac in avail}
            elif strategy_mode == "rf_only":
                target_notionals = {}
            else:
                raise ValueError(f"Unknown strategy_mode: {strategy_mode}")

        # 2. Mark-to-market, rollovers, and rebalance fills at OPEN(t) (or override 10:10 MSK)
        for ac, front_list in series_fronts.items():
            pos = positions.get(ac)
            c_curr = front_list[t]
            row_curr = c_curr["by_date"].get(dt) if c_curr is not None else None
            if c_curr is None or not is_valid_bar(row_curr):
                # If holding an expiring contract past its roll date while incoming has no valid bar yet,
                # close the outgoing contract cleanly at OPEN(t) rather than holding past expiration.
                if pos is not None and t >= pos["contract"]["roll_idx"]:
                    row_old = pos["contract"]["by_date"].get(dt)
                    if is_valid_bar(row_old):
                        assert row_old is not None
                        open_old = float(row_old["OPEN"])
                        mult_old = row_multiplier(row_old)
                        old_qty = pos["qty"]
                        vm_gap = old_qty * (open_old - pos["last_close"]) * mult_old
                        turn = abs(old_qty * open_old * mult_old)
                        cost = turn * cost_rate
                        total_turnover_rub += turn
                        total_costs_rub += cost
                        asset_costs[ac] += cost
                        net_asset = vm_gap - cost
                        equity += net_asset
                        asset_pnl[ac] += net_asset
                        positions.pop(ac, None)
                continue
            assert row_curr is not None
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

            # Resolve execution price for incoming/current contract
            exec_curr = float(row_curr["OPEN"])
            if exec_price_overrides is not None:
                ov = exec_price_overrides.get((c_curr["secid"], dt))
                if ov is not None and is_pos_finite(ov):
                    exec_curr = float(ov)
                    exec_override_hits += 1
                else:
                    exec_override_misses += 1

            # Gap VM on existing position up to execution price
            old_qty = pos["qty"] if pos is not None else 0.0
            if pos is not None:
                if rolled:
                    old_contract = pos["contract"]
                    row_old = old_contract["by_date"].get(dt)
                    if not is_valid_bar(row_old):
                        raise RuntimeError(f"Missing outgoing bar for rollover {ac} {pos['secid']} on {dt}")
                    assert row_old is not None
                    exec_old = float(row_old["OPEN"])
                    if exec_price_overrides is not None:
                        ov_old = exec_price_overrides.get((pos["secid"], dt))
                        if ov_old is not None and is_pos_finite(ov_old):
                            exec_old = float(ov_old)
                            exec_override_hits += 1
                        else:
                            exec_override_misses += 1
                    mult_old = row_multiplier(row_old)
                    vm_gap = old_qty * (exec_old - pos["last_close"]) * mult_old
                    old_notional_at_exec = old_qty * exec_old * mult_old
                else:
                    vm_gap = old_qty * (exec_curr - pos["last_close"]) * mult_curr
                    old_notional_at_exec = old_qty * exec_curr * mult_curr
            else:
                vm_gap = 0.0
                old_notional_at_exec = 0.0

            # Target quantity at execution price
            if rebal:
                t_notional = target_notionals.get(ac, 0.0)
                raw_qty = t_notional / (exec_curr * mult_curr) if t_notional != 0.0 else 0.0
            else:
                raw_qty = old_notional_at_exec / (exec_curr * mult_curr)

            new_qty = float(round(raw_qty)) if integer_contracts else raw_qty

            # Costs
            if rolled:
                rollover_trades += 1
                turn = abs(old_notional_at_exec) + abs(new_qty * exec_curr * mult_curr)
            else:
                turn = abs((new_qty - old_qty) * exec_curr * mult_curr)
            cost = turn * cost_rate
            total_turnover_rub += turn
            total_costs_rub += cost
            asset_costs[ac] += cost

            if rebal:
                old_sign = 1 if old_qty > 0 else (-1 if old_qty < 0 else 0)
                new_sign = 1 if new_qty > 0 else (-1 if new_qty < 0 else 0)
                if old_sign != new_sign and (old_sign != 0 or new_sign != 0):
                    direction_changes += 1

            # Intraday VM from execution price to CLOSE(t)
            vm_intra = new_qty * (close_curr - exec_curr) * mult_curr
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

    metrics = compute_performance_metrics(dates_out, equities, daily_returns, rf_returns, initial_capital)
    metrics.update({
        "rebalanceCount": rebalance_count,
        "directionChanges": direction_changes,
        "convictionChanges": conviction_changes,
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
        "execOverrideHits": exec_override_hits,
        "execOverrideMisses": exec_override_misses,
    })
    return {
        "metrics": metrics,
        "dates": dates_out,
        "equities": equities,
        "dailyReturns": daily_returns,
        "rfReturns": rf_returns,
        "weeklyConvictions": weekly_convictions,
    }


def randomize_conviction_blocks(
    weekly_convs: dict[str, list[float]],
    seed: int,
) -> dict[str, list[float]]:
    """Preserve exact distribution of holding-period run lengths and conviction amplitudes
    `|c_i|` per asset while randomly permuting run order and flipping non-zero signs."""
    rng = random.Random(seed)
    out: dict[str, list[float]] = {}
    for ac, seq in weekly_convs.items():
        runs: list[tuple[float, int]] = []
        i = 0
        while i < len(seq):
            j = i + 1
            while j < len(seq) and seq[j] == seq[i]:
                j += 1
            runs.append((abs(seq[i]), j - i))
            i = j
        rng.shuffle(runs)
        rebuilt: list[float] = []
        for mag, ln in runs:
            if mag == 0.0:
                rebuilt.extend([0.0] * ln)
            else:
                sign = rng.choice([-1.0, 1.0])
                rebuilt.extend([sign * mag] * ln)
        out[ac] = rebuilt
    return out


def compute_yearly_breakdown(
    dates: list[str],
    daily_returns: list[float],
    rf_returns: list[float],
) -> list[dict[str, Any]]:
    years = sorted({d[:4] for d in dates})
    out: list[dict[str, Any]] = []
    for y in years:
        eq = 1.0
        rf_eq = 1.0
        peak = 1.0
        max_dd = 0.0
        n_days = 0
        for d, r, rf in zip(dates, daily_returns, rf_returns):
            if d[:4] == y:
                eq *= 1.0 + r
                rf_eq *= 1.0 + rf
                if eq > peak:
                    peak = eq
                dd = (peak - eq) / peak
                if dd > max_dd:
                    max_dd = dd
                n_days += 1
        out.append({
            "year": y,
            "days": n_days,
            "strategyReturnPct": round((eq - 1.0) * 100.0, 2),
            "rfReturnPct": round((rf_eq - 1.0) * 100.0, 2),
            "excessPct": round(((eq - 1.0) - (rf_eq - 1.0)) * 100.0, 2),
            "maxDrawdownPct": round(max_dd * 100.0, 2),
        })
    return out


def apply_rf_annual_tax(
    dates: list[str],
    daily_returns: list[float],
    initial_capital: float = INITIAL_CAPITAL_RUB,
    tax_rate: float = 0.13,
) -> dict[str, Any]:
    """Apply Russian 13% annual NDFL on positive calendar-year profit with loss carryforward."""
    if not dates:
        return {}
    eq = float(initial_capital)
    year_start_eq = eq
    loss_cf = 0.0
    total_tax = 0.0
    curr_year = dates[0][:4]
    yearly_taxes: dict[str, float] = {}

    for i, (dt, r) in enumerate(zip(dates, daily_returns)):
        yr = dt[:4]
        if yr != curr_year:
            # Settle tax for finished year `curr_year`
            pnl = eq - year_start_eq
            if pnl > 0:
                taxable = max(0.0, pnl - loss_cf)
                loss_cf = max(0.0, loss_cf - pnl)
                tax = taxable * tax_rate
                eq -= tax
                total_tax += tax
                yearly_taxes[curr_year] = round(tax, 2)
            else:
                loss_cf += -pnl
                yearly_taxes[curr_year] = 0.0
            curr_year = yr
            year_start_eq = eq
        eq *= 1.0 + r

    # Settle final year
    pnl = eq - year_start_eq
    if pnl > 0:
        taxable = max(0.0, pnl - loss_cf)
        tax = taxable * tax_rate
        eq -= tax
        total_tax += tax
        yearly_taxes[curr_year] = round(tax, 2)
    else:
        yearly_taxes[curr_year] = 0.0

    cal_days = max(1, (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days)
    tot_ret = eq / initial_capital - 1.0
    cagr = (eq / initial_capital) ** (365.0 / cal_days) - 1.0 if eq > 0 else -1.0
    return {
        "afterTaxFinalEquityRub": round(eq, 2),
        "afterTaxTotalReturnPct": round(tot_ret * 100.0, 2),
        "afterTaxCagrPct": round(cagr * 100.0, 2),
        "totalTaxPaidRub": round(total_tax, 2),
        "yearlyTaxesRub": yearly_taxes,
    }


def evaluate_2014_2019(h13b_dir: Path) -> dict[str, Any]:
    benchmarks = json.loads((h13b_dir / "benchmarks.json").read_text(encoding="utf-8"))
    spot_checks = json.loads((h13b_dir / "spot_checks.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13b_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13B_SERIES
    }

    calendar = build_h13b_calendar(series_data)
    moexrepo_pct, moexrepo_meta = build_rate_series(benchmarks["MOEXREPO"], calendar)
    rf_daily = compute_rf_daily_returns(calendar, moexrepo_pct)
    repo_vs_rusfar = audit_moexrepo_vs_rusfar(benchmarks)

    series_fronts: dict[str, list[dict[str, Any] | None]] = {}
    series_rolls: dict[str, list[dict[str, Any]]] = {}
    series_signals: dict[str, tuple[list[float | None], list[float | None]]] = {}
    for ac in H13B_SERIES:
        front, rolls = build_front_schedule_h13b(series_data[ac], calendar)
        series_fronts[ac] = front
        series_rolls[ac] = rolls
        series_signals[ac] = build_signal_series(front, calendar)

    data_audit = audit_2014_2019_data(series_data, series_fronts, series_rolls, calendar, spot_checks)

    start_idx = next(i for i, d in enumerate(calendar) if d >= EVAL_START_DATE)
    end_idx = len(calendar) - 1

    # Primary fixed multi-horizon ensemble (base 3 bps and stress 6 bps)
    cand_base = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, BASE_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
    )
    cand_stress = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
    )

    # Benchmarks (at stress 6 bps)
    rf_only = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "rf_only",
    )
    mix_bh = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "mix_bh",
    )
    ew5_bh = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "ew_bh",
    )

    # Bootstrap 90% CI on daily excess return (r_strat - r_rf)
    diff_rf = [r - rf for r, rf in zip(cand_stress["dailyReturns"], cand_stress["rfReturns"])]
    boot_rf = block_bootstrap_ci(cand_stress["dates"], diff_rf, BOOTSTRAP_REPEATS, BOOTSTRAP_SEED_H13B)

    # 200 matched-block random controls
    rand_returns: list[float] = []
    rand_sharpes: list[float] = []
    for seed in range(1, RANDOM_RUNS + 1):
        ov = randomize_conviction_blocks(cand_stress["weeklyConvictions"], seed)
        r_sim = simulate_ensemble(
            calendar, rf_daily, series_fronts, series_signals,
            start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
            PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
            conviction_overrides=ov,
        )
        rand_returns.append(r_sim["metrics"]["totalReturnPct"])
        rand_sharpes.append(r_sim["metrics"]["excessSharpe"])
    rand_p95 = percentile(rand_returns, 0.95) or 0.0
    rand_p50 = percentile(rand_returns, 0.50) or 0.0
    cand_ret = cand_stress["metrics"]["totalReturnPct"]
    rand_beat = sum(1 for x in rand_returns if x >= cand_ret)

    # Stability perturbations (6 configs: tv 0.15, tv 0.25, and 4 drop-one horizon ensembles)
    perturbation_results: list[dict[str, Any]] = []
    for p in PERTURBATIONS:
        sim_p = simulate_ensemble(
            calendar, rf_daily, series_fronts, series_signals,
            start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
            p["lookbacks"], p["targetVol"],
        )
        perturbation_results.append({
            "name": p["name"],
            "lookbacks": list(p["lookbacks"]),
            "targetVol": p["targetVol"],
            "totalReturnPct": sim_p["metrics"]["totalReturnPct"],
            "excessReturnPct": sim_p["metrics"]["excessReturnPct"],
            "excessSharpe": sim_p["metrics"]["excessSharpe"],
            "maxDrawdownPct": sim_p["metrics"]["maxDrawdownPct"],
            "marginBreaches": sim_p["metrics"]["marginBreaches"],
            "positiveExcess": sim_p["metrics"]["excessReturnPct"] > 0,
        })

    # Cost sweep (break-even)
    cost_sweep = []
    for bps in (0.0, 3.0, 6.0, 10.0, 15.0, 20.0, 30.0, 40.0):
        s_c = simulate_ensemble(
            calendar, rf_daily, series_fronts, series_signals,
            start_idx, end_idx, bps, "cta_ensemble",
            PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        )
        cost_sweep.append({
            "costBpsPerSide": bps,
            "totalReturnPct": s_c["metrics"]["totalReturnPct"],
            "excessReturnPct": s_c["metrics"]["excessReturnPct"],
            "excessSharpe": s_c["metrics"]["excessSharpe"],
        })

    # Realism sensitivities: integer contracts, collateral drag (85%, 90%), 13% annual tax
    int_10m = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        initial_capital=10_000_000.0, integer_contracts=True,
    )
    int_1m = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        initial_capital=1_000_000.0, integer_contracts=True,
    )
    int_500k = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        initial_capital=500_000.0, integer_contracts=True,
    )
    coll_85 = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        collateral_eff=0.85,
    )
    coll_90 = simulate_ensemble(
        calendar, rf_daily, series_fronts, series_signals,
        start_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        collateral_eff=0.90,
    )
    tax_strat = apply_rf_annual_tax(cand_stress["dates"], cand_stress["dailyReturns"])
    tax_coll85 = apply_rf_annual_tax(coll_85["dates"], coll_85["dailyReturns"])
    tax_rf = apply_rf_annual_tax(rf_only["dates"], rf_only["dailyReturns"])

    # Go/No-Go criteria check (all 7 preregistered criteria on 2014-2019 at 6 bps stress)
    m_c = cand_stress["metrics"]
    m_mix = mix_bh["metrics"]
    m_ew5 = ew5_bh["metrics"]

    c1_pos_excess = m_c["excessReturnPct"] > 0
    c2_boot_ci = boot_rf["ci90LowBps"] > 0
    sharpe_ok_mix = (m_c["excessSharpe"] >= m_mix["excessSharpe"]) or (
        m_c["excessSharpe"] >= m_mix["excessSharpe"] - 0.1
        and m_c["maxDrawdownPct"] <= m_mix["maxDrawdownPct"] * (2.0 / 3.0)
    )
    sharpe_ok_ew5 = (m_c["excessSharpe"] >= m_ew5["excessSharpe"]) or (
        m_c["excessSharpe"] >= m_ew5["excessSharpe"] - 0.1
        and m_c["maxDrawdownPct"] <= m_ew5["maxDrawdownPct"] * (2.0 / 3.0)
    )
    c3_sharpe = sharpe_ok_mix and sharpe_ok_ew5
    c4_random = m_c["totalReturnPct"] > rand_p95
    c5_activity = m_c["rebalanceCount"] >= 36 and m_c["convictionChanges"] >= 100
    c6_stability = all(p["positiveExcess"] for p in perturbation_results)
    c7_margin = m_c["marginBreaches"] == 0

    criteria = {
        "c1_positiveExcessVsMoexrepo": c1_pos_excess,
        "c2_bootstrap90LowGt0": c2_boot_ci,
        "c3_sharpeVsMixAndEw5": c3_sharpe,
        "c3_detail_vsMix": sharpe_ok_mix,
        "c3_detail_vsEw5": sharpe_ok_ew5,
        "c4_aboveRandomP95": c4_random,
        "c5_activity": c5_activity,
        "c6_all6PerturbationsPositive": c6_stability,
        "c7_zeroMarginBreaches": c7_margin,
    }
    verdict = "go" if (data_audit["allSeriesPass"] and all(criteria.values())) else "no-go"

    return {
        "window": {
            "warmupStart": calendar[0],
            "evalStart": calendar[start_idx],
            "evalEnd": calendar[end_idx],
            "evalDays": end_idx - start_idx + 1,
            "months": boot_rf["months"],
            "series": list(H13B_SERIES.keys()),
        },
        "dataAudit": data_audit,
        "moexrepoAudit": moexrepo_meta,
        "moexrepoVsRusfar2018_2019": repo_vs_rusfar,
        "primaryConfig": {"lookbacks": list(PRIMARY_LOOKBACKS), "targetVol": PRIMARY_TARGET_VOL},
        "candidateBase3bps": cand_base["metrics"],
        "candidateStress6bps": m_c,
        "yearlyBreakdownStress6bps": compute_yearly_breakdown(
            cand_stress["dates"], cand_stress["dailyReturns"], cand_stress["rfReturns"]
        ),
        "benchmarksStress6bps": {
            "MOEXREPO_100pct": rf_only["metrics"],
            "MIX_BH": m_mix,
            "EW5_BH": m_ew5,
        },
        "bootstrapVsMoexrepo": boot_rf,
        "randomControl": {
            "runs": RANDOM_RUNS,
            "medianReturnPct": round(rand_p50, 4),
            "p95ReturnPct": round(rand_p95, 4),
            "maxReturnPct": round(max(rand_returns), 4),
            "medianExcessSharpe": round(statistics.median(rand_sharpes), 4),
            "runsBeatingCandidate": rand_beat,
        },
        "perturbationsStress6bps": perturbation_results,
        "costSweep": cost_sweep,
        "realismSensitivitiesStress6bps": {
            "integer10M": int_10m["metrics"],
            "integer1M": int_1m["metrics"],
            "integer500k": int_500k["metrics"],
            "collateral85pct": coll_85["metrics"],
            "collateral90pct": coll_90["metrics"],
            "afterTax13pctStrategy": tax_strat,
            "afterTax13pctCollateral85": tax_coll85,
            "afterTax13pctMoexrepo": tax_rf,
        },
        "criteria": criteria,
        "verdict": verdict,
    }


def evaluate_2024_2026_diagnostic(h13_dir: Path, h13b_dir: Path) -> dict[str, Any]:
    """Part 2: Secondary cross-regime check on frozen 2024-2026 + 10:10 MSK execution audit."""
    benchmarks = json.loads((h13_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps = json.loads((h13_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data_7 = {
        ac: json.loads((h13_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13_DATED_SERIES
    }
    intraday_raw = json.loads((h13b_dir / "intraday_2024_2026_10m.json").read_text(encoding="utf-8"))

    calendar = build_forts_calendar(series_data_7, perps)
    rusfar_pct = build_rusfar_series(benchmarks, calendar)
    rf_daily = compute_rf_daily_returns(calendar, rusfar_pct)
    holdout_idx = next(i for i, d in enumerate(calendar) if d >= HOLDOUT_START)
    end_idx = len(calendar) - 1

    fronts_7: dict[str, list[dict[str, Any] | None]] = {}
    signals_7: dict[str, tuple[list[float | None], list[float | None]]] = {}
    for ac in H13_DATED_SERIES:
        f, _ = build_front_schedule(series_data_7[ac], calendar)
        fronts_7[ac] = f
        signals_7[ac] = build_signal_series(f, calendar)

    fronts_5 = {ac: fronts_7[ac] for ac in H13B_SERIES}
    signals_5 = {ac: signals_7[ac] for ac in H13B_SERIES}

    # Parse 10:10 MSK overrides & audit coverage/liquidity
    overrides_1010: dict[tuple[str, str], float] = {}
    source_counts: dict[str, int] = {}
    vol_ratios: list[float] = []
    price_diffs_bps: list[float] = []
    for key, info in intraday_raw.items():
        secid, dt = key.split("|", 1)
        src = info.get("source", "missing")
        source_counts[src] = source_counts.get(src, 0) + 1
        ep = info.get("execPrice")
        if ep is not None and is_pos_finite(ep):
            overrides_1010[(secid, dt)] = float(ep)
            fo = info.get("firstBarOpen")
            if is_pos_finite(fo):
                price_diffs_bps.append(abs(float(ep) - float(fo)) / float(fo) * 10_000.0)
            v1 = info.get("firstBarVol")
            v10 = info.get("bar1000Vol")
            if is_pos_finite(v1) and is_pos_finite(v10):
                vol_ratios.append(float(v10) / float(v1))

    # 7-series ensemble: OPEN vs 10:10 MSK
    ens7_open_base = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, BASE_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
    )
    ens7_open_stress = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
    )
    ens7_1010_stress = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        exec_price_overrides=overrides_1010,
    )
    ens7_coll85 = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        collateral_eff=0.85,
        exec_price_overrides=overrides_1010,
    )
    ens7_int_10m = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        initial_capital=10_000_000.0, integer_contracts=True,
        exec_price_overrides=overrides_1010,
    )
    ens7_int_1m = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        initial_capital=1_000_000.0, integer_contracts=True,
        exec_price_overrides=overrides_1010,
    )
    rf_2024 = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "rf_only",
    )

    # 7-series perturbations (both OPEN and 10:10 MSK)
    pert_7: list[dict[str, Any]] = []
    for p in PERTURBATIONS:
        s_open = simulate_ensemble(
            calendar, rf_daily, fronts_7, signals_7,
            holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
            p["lookbacks"], p["targetVol"],
        )
        s_1010 = simulate_ensemble(
            calendar, rf_daily, fronts_7, signals_7,
            holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
            p["lookbacks"], p["targetVol"],
            exec_price_overrides=overrides_1010,
        )
        pert_7.append({
            "name": p["name"],
            "lookbacks": list(p["lookbacks"]),
            "targetVol": p["targetVol"],
            "openExcessPct": s_open["metrics"]["excessReturnPct"],
            "openExcessSharpe": s_open["metrics"]["excessSharpe"],
            "m1010ExcessPct": s_1010["metrics"]["excessReturnPct"],
            "m1010ExcessSharpe": s_1010["metrics"]["excessSharpe"],
            "positiveBoth": s_open["metrics"]["excessReturnPct"] > 0 and s_1010["metrics"]["excessReturnPct"] > 0,
        })

    # 5-series apples-to-apples (BR, GOLD, SILV, Si, MIX) on 2024-2026
    ens5_open = simulate_ensemble(
        calendar, rf_daily, fronts_5, signals_5,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
    )
    ens5_1010 = simulate_ensemble(
        calendar, rf_daily, fronts_5, signals_5,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        PRIMARY_LOOKBACKS, PRIMARY_TARGET_VOL,
        exec_price_overrides=overrides_1010,
    )

    # Also check H13a single-L=20 at 10:10 MSK vs OPEN for direct comparison
    h13a_l20_open = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        (20,), 0.20,
    )
    h13a_l20_1010 = simulate_ensemble(
        calendar, rf_daily, fronts_7, signals_7,
        holdout_idx, end_idx, STRESS_COST_BPS, "cta_ensemble",
        (20,), 0.20,
        exec_price_overrides=overrides_1010,
    )

    boot_7_1010 = block_bootstrap_ci(
        ens7_1010_stress["dates"],
        [r - rf for r, rf in zip(ens7_1010_stress["dailyReturns"], ens7_1010_stress["rfReturns"])],
        BOOTSTRAP_REPEATS,
        BOOTSTRAP_SEED_H13B,
    )

    return {
        "note": "Secondary cross-regime diagnostic only (2024-2026 was previously observed in H13a).",
        "window": {
            "start": calendar[holdout_idx],
            "end": calendar[end_idx],
            "days": end_idx - holdout_idx + 1,
        },
        "intraday10mAudit": {
            "totalPairsFetched": len(intraday_raw),
            "resolvedPairs": len(overrides_1010),
            "sourceCounts": source_counts,
            "medianAbsDiffMorningVs1010Bps": round(statistics.median(price_diffs_bps), 2) if price_diffs_bps else None,
            "p90AbsDiffMorningVs1010Bps": round(percentile(price_diffs_bps, 0.90) or 0.0, 2) if price_diffs_bps else None,
            "medianVolRatio1000VsFirstBar": round(statistics.median(vol_ratios), 2) if vol_ratios else None,
        },
        "ensemble7_base3bps_open": ens7_open_base["metrics"],
        "ensemble7_stress6bps_open": ens7_open_stress["metrics"],
        "ensemble7_stress6bps_1010": ens7_1010_stress["metrics"],
        "ensemble7_yearly_1010": compute_yearly_breakdown(
            ens7_1010_stress["dates"], ens7_1010_stress["dailyReturns"], ens7_1010_stress["rfReturns"]
        ),
        "ensemble7_bootstrap_1010": boot_7_1010,
        "ensemble7_perturbations": pert_7,
        "ensemble7_all6PerturbationsPositive": all(p["positiveBoth"] for p in pert_7),
        "ensemble7_realism_1010": {
            "collateral85pct": ens7_coll85["metrics"],
            "integer10M": ens7_int_10m["metrics"],
            "integer1M": ens7_int_1m["metrics"],
            "afterTax13pct_1010": apply_rf_annual_tax(ens7_1010_stress["dates"], ens7_1010_stress["dailyReturns"]),
            "afterTax13pct_coll85_1010": apply_rf_annual_tax(ens7_coll85["dates"], ens7_coll85["dailyReturns"]),
            "afterTax13pct_rusfar": apply_rf_annual_tax(rf_2024["dates"], rf_2024["dailyReturns"]),
        },
        "ensemble5_stress6bps_open": ens5_open["metrics"],
        "ensemble5_stress6bps_1010": ens5_1010["metrics"],
        "h13aSingleL20_openVs1010": {
            "openTotalReturnPct": h13a_l20_open["metrics"]["totalReturnPct"],
            "openExcessPct": h13a_l20_open["metrics"]["excessReturnPct"],
            "openExcessSharpe": h13a_l20_open["metrics"]["excessSharpe"],
            "m1010TotalReturnPct": h13a_l20_1010["metrics"]["totalReturnPct"],
            "m1010ExcessPct": h13a_l20_1010["metrics"]["excessReturnPct"],
            "m1010ExcessSharpe": h13a_l20_1010["metrics"]["excessSharpe"],
        },
    }


def main() -> None:
    h13b_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13b")
    h13_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tmp/h13")
    out_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("docs/research/h13b-results.json")

    part1 = evaluate_2014_2019(h13b_dir)
    part2 = evaluate_2024_2026_diagnostic(h13_dir, h13b_dir) if (h13_dir / "perpetuals.json").exists() else None

    result = {
        "experiment": "H13b",
        "part1_unseen_2014_2019": part1,
        "part2_diagnostic_2024_2026": part2,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Concise console summary
    p1 = part1
    m1 = p1["candidateStress6bps"]
    print("=== H13b Part 1: Unseen 2014-2019 (5 series, 6 bps/side stress) ===")
    print(f"Data audit pass: {p1['dataAudit']['allSeriesPass']} (spot missing: {len(p1['dataAudit']['spotCheckMissing'])})")
    print(
        f"Ensemble {{20,40,60,120}} tv=0.20: total={m1['totalReturnPct']:+.2f}% "
        f"(CAGR {m1['cagrPct']:.2f}%), MOEXREPO={m1['rfTotalReturnPct']:+.2f}%, "
        f"excess={m1['excessReturnPct']:+.2f} pp, exSharpe={m1['excessSharpe']:.4f}, "
        f"maxDD={m1['maxDrawdownPct']:.2f}%"
    )
    print(
        f"Bootstrap 90% CI: [{p1['bootstrapVsMoexrepo']['ci90LowBps']:+.2f}, "
        f"{p1['bootstrapVsMoexrepo']['ci90HighBps']:+.2f}] bps/day | "
        f"Random p95={p1['randomControl']['p95ReturnPct']:+.2f}% "
        f"(beat: {p1['randomControl']['runsBeatingCandidate']}/200)"
    )
    print(f"Criteria: {p1['criteria']}")
    print(f"VERDICT (2014-2019 unseen): {p1['verdict'].upper()}")

    if part2:
        m2o = part2["ensemble7_stress6bps_open"]
        m2m = part2["ensemble7_stress6bps_1010"]
        print("\n=== H13b Part 2: Diagnostic 2024-2026 (7 series, OPEN vs 10:10 MSK, 6 bps stress) ===")
        print(
            f"OPEN     : total={m2o['totalReturnPct']:+.2f}%, excess={m2o['excessReturnPct']:+.2f} pp, "
            f"exSharpe={m2o['excessSharpe']:.4f}, maxDD={m2o['maxDrawdownPct']:.2f}%"
        )
        print(
            f"10:10 MSK: total={m2m['totalReturnPct']:+.2f}%, excess={m2m['excessReturnPct']:+.2f} pp, "
            f"exSharpe={m2m['excessSharpe']:.4f}, maxDD={m2m['maxDrawdownPct']:.2f}%, "
            f"all 6 perturbations positive: {part2['ensemble7_all6PerturbationsPositive']}"
        )
    print(f"\nWrote {out_path}")


if __name__ == "__main__":
    main()
