"""Independent Decimal verifier for the primary H13b unseen 2014-2019 ensemble run.

Recomputes the exact mark-to-market equity curve, variation margin, rollovers, costs,
and MOEXREPO accrual from raw `tmp/h13b/` JSON files using `decimal.Decimal` arithmetic,
and asserts agreement with `docs/research/h13b-results.json` within 0.05 RUB.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from datetime import date
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from h13 import is_finite_num, is_pos_finite, is_valid_bar, row_to_dict
from h13b import (
    PRIMARY_LOOKBACKS,
    PRIMARY_TARGET_VOL,
    build_front_schedule_h13b,
    build_h13b_calendar,
    build_rate_series,
    build_signal_series,
    compute_ensemble_signal_and_vol,
    is_new_week,
)
from h13b_data import EVAL_START_DATE, H13B_SERIES

getcontext().prec = 28


def d(x: float | int | str) -> Decimal:
    return Decimal(str(x))


def row_mult_dec(row: dict[str, Any]) -> Decimal:
    opv, op, sp = row.get("OPENPOSITIONVALUE"), row.get("OPENPOSITION"), row.get("SETTLEPRICE")
    if is_pos_finite(opv) and is_pos_finite(op) and is_pos_finite(sp):
        return d(opv) / (d(op) * d(sp))
    val, vol, wap = row.get("VALUE"), row.get("VOLUME"), row.get("WAPRICE")
    if is_pos_finite(val) and is_pos_finite(vol) and is_pos_finite(wap):
        return d(val) / (d(vol) * d(wap))
    raise ValueError(f"Missing multiplier for {row.get('SECID')} on {row.get('TRADEDATE')}")


def verify_h13b(h13b_dir: Path, results_path: Path) -> None:
    results = json.loads(results_path.read_text(encoding="utf-8"))
    reported = results["part1_unseen_2014_2019"]["candidateStress6bps"]

    benchmarks = json.loads((h13b_dir / "benchmarks.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13b_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13B_SERIES
    }

    calendar = build_h13b_calendar(series_data)
    moexrepo_pct, _ = build_rate_series(benchmarks["MOEXREPO"], calendar)

    fronts: dict[str, list[dict[str, Any] | None]] = {}
    signals: dict[str, tuple[list[float | None], list[float | None]]] = {}
    for ac in H13B_SERIES:
        f, _ = build_front_schedule_h13b(series_data[ac], calendar)
        fronts[ac] = f
        signals[ac] = build_signal_series(f, calendar)

    start_idx = next(i for i, dt in enumerate(calendar) if dt >= EVAL_START_DATE)
    end_idx = len(calendar) - 1

    equity = Decimal("10000000")
    cost_rate = Decimal("0.0006")  # 6 bps/side stress
    margin_rate = Decimal("0.20")
    max_single = Decimal("0.50")
    max_gross = Decimal("2.0")
    tv = d(PRIMARY_TARGET_VOL)
    positions: dict[str, dict[str, Any]] = {}

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity

        if t > start_idx:
            gross_prev = sum(
                (abs(p["qty"]) * p["last_close"] * p["last_mult"] for p in positions.values()),
                Decimal("0"),
            )
            free_cash = max(Decimal("0"), eq_prev - margin_rate * gross_prev)
            delta_days = (date.fromisoformat(calendar[t]) - date.fromisoformat(calendar[t - 1])).days
            rf_ret = (d(moexrepo_pct[t - 1]) / Decimal("100")) * (Decimal(delta_days) / Decimal("365"))
            equity += free_cash * rf_ret

        rebal = is_new_week(calendar, t, start_idx)
        targets: dict[str, Decimal] = {}
        if rebal:
            convs: dict[str, Decimal] = {}
            vols: dict[str, Decimal] = {}
            for ac, (s_rets, l_rets) in signals.items():
                c_today = fronts[ac][t]
                if c_today is None or not is_valid_bar(c_today["by_date"].get(dt)):
                    continue
                sv = compute_ensemble_signal_and_vol(s_rets, l_rets, t - 1, PRIMARY_LOOKBACKS)
                if sv is not None:
                    convs[ac] = d(sv[0])
                    vols[ac] = d(sv[1])
            if convs:
                k_elig = Decimal(len(convs))
                cap_s = max_single * eq_prev
                for ac, c_val in convs.items():
                    if c_val == 0:
                        targets[ac] = Decimal("0")
                    else:
                        raw_n = c_val * (eq_prev * tv / k_elig) / vols[ac]
                        targets[ac] = max(-cap_s, min(cap_s, raw_n))
                gross_t = sum((abs(v) for v in targets.values()), Decimal("0"))
                if gross_t > max_gross * eq_prev and gross_t > 0:
                    sc = (max_gross * eq_prev) / gross_t
                    targets = {ac: v * sc for ac, v in targets.items()}

        for ac, front_list in fronts.items():
            pos = positions.get(ac)
            c_curr = front_list[t]
            row_curr = c_curr["by_date"].get(dt) if c_curr is not None else None
            if c_curr is None or not is_valid_bar(row_curr):
                if pos is not None and t >= pos["contract"]["roll_idx"]:
                    row_old = pos["contract"]["by_date"].get(dt)
                    if is_valid_bar(row_old):
                        assert row_old is not None
                        open_old = d(row_old["OPEN"])
                        mult_old = row_mult_dec(row_old)
                        old_qty = pos["qty"]
                        vm_gap = old_qty * (open_old - pos["last_close"]) * mult_old
                        cost = abs(old_qty * open_old * mult_old) * cost_rate
                        equity += vm_gap - cost
                        positions.pop(ac, None)
                continue
            assert row_curr is not None
            open_curr = d(row_curr["OPEN"])
            close_curr = d(row_curr["CLOSE"])
            mult_curr = row_mult_dec(row_curr)
            rolled = pos is not None and pos["secid"] != c_curr["secid"]

            if not rebal and not rolled:
                if pos is not None:
                    equity += pos["qty"] * (close_curr - pos["last_close"]) * mult_curr
                    pos["last_close"] = close_curr
                    pos["last_mult"] = mult_curr
                continue

            old_qty = pos["qty"] if pos is not None else Decimal("0")
            if pos is not None:
                if rolled:
                    row_old = pos["contract"]["by_date"].get(dt)
                    assert row_old is not None and is_valid_bar(row_old)
                    open_old = d(row_old["OPEN"])
                    mult_old = row_mult_dec(row_old)
                    vm_gap = old_qty * (open_old - pos["last_close"]) * mult_old
                    old_notional = old_qty * open_old * mult_old
                else:
                    vm_gap = old_qty * (open_curr - pos["last_close"]) * mult_curr
                    old_notional = old_qty * open_curr * mult_curr
            else:
                vm_gap = Decimal("0")
                old_notional = Decimal("0")

            if rebal:
                tn = targets.get(ac, Decimal("0"))
                new_qty = tn / (open_curr * mult_curr) if tn != 0 else Decimal("0")
            else:
                new_qty = old_notional / (open_curr * mult_curr)

            if rolled:
                turn = abs(old_notional) + abs(new_qty * open_curr * mult_curr)
            else:
                turn = abs((new_qty - old_qty) * open_curr * mult_curr)
            cost = turn * cost_rate
            vm_intra = new_qty * (close_curr - open_curr) * mult_curr
            equity += vm_gap + vm_intra - cost

            if new_qty == 0:
                positions.pop(ac, None)
            else:
                positions[ac] = {
                    "secid": c_curr["secid"],
                    "contract": c_curr,
                    "qty": new_qty,
                    "last_close": close_curr,
                    "last_mult": mult_curr,
                }

    reported_eq = Decimal(str(reported["finalEquityRub"]))
    diff = abs(equity - reported_eq)
    print(f"Decimal verified equity: {equity:.4f} RUB | Reported: {reported_eq:.2f} RUB | Diff: {diff:.6f} RUB")
    if diff > Decimal("0.05"):
        raise AssertionError(f"Decimal verification mismatch: {diff} RUB > 0.05 RUB")
    print("H13b independent Decimal verification PASSED.")


if __name__ == "__main__":
    h13b_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13b")
    results_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h13b-results.json")
    verify_h13b(h13b_dir, results_path)
