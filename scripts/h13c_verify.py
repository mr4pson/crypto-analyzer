"""Independent Decimal verifier for the H13c primary holdout run (`stress6bps_netted`).

Recomputes the exact mark-to-market equity curve, perpetual SWAPRATE, IMOEXDIV dividend
adjustments, quarterly rollovers, costs, and RUSFAR accrual from raw `tmp/h13/` and
`tmp/h13c/` JSON snapshots using `decimal.Decimal` arithmetic.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from h13 import build_forts_calendar, build_front_schedule, is_finite_num, is_pos_finite, is_valid_bar
from h13_data import DATED_SERIES as H13_DATED_SERIES
from h13a import build_rusfar_series, is_new_week
from h13c import (
    PAIR_SPECS,
    build_extra_by_date,
    build_perp_by_date,
    compute_pair_edge,
    is_valid_perp_bar,
)
from h13c_data import HOLDOUT_START

getcontext().prec = 28


def d(x: float | int | str) -> Decimal:
    return Decimal(str(x))


def mult_dec(row: dict[str, Any]) -> Decimal:
    opv, op, sp = row.get("OPENPOSITIONVALUE"), row.get("OPENPOSITION"), row.get("SETTLEPRICE")
    if is_pos_finite(opv) and is_pos_finite(op) and is_pos_finite(sp):
        return d(opv) / (d(op) * d(sp))
    val, vol, wap = row.get("VALUE"), row.get("VOLUME"), row.get("WAPRICE")
    if is_pos_finite(val) and is_pos_finite(vol) and is_pos_finite(wap):
        return d(val) / (d(vol) * d(wap))
    raise ValueError(f"Missing multiplier for {row.get('SECID')} on {row.get('TRADEDATE')}")


def verify_h13c(h13_dir: Path, h13c_dir: Path, results_path: Path) -> None:
    results = json.loads(results_path.read_text(encoding="utf-8"))
    w_star = int(results["selectedOnDev"]["W"])
    tau_star = float(results["selectedOnDev"]["tau"])
    reported = results["holdoutCandidate"]["stress6bps_netted"]

    benchmarks = json.loads((h13_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps_raw = json.loads((h13_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {
        ac: json.loads((h13_dir / f"series_{ac}.json").read_text(encoding="utf-8"))
        for ac in H13_DATED_SERIES
    }
    extra_raw = json.loads((h13c_dir / "extra_series.json").read_text(encoding="utf-8"))
    extra_by_date = build_extra_by_date(extra_raw)
    imoexdiv = {
        dt: d(r["CLOSE"])
        for dt, r in extra_by_date["IMOEXDIV"].items()
        if is_finite_num(r.get("CLOSE"))
    }

    calendar = build_forts_calendar(series_data, perps_raw)
    rusfar_pct = build_rusfar_series(benchmarks, calendar)
    perp_by_date = build_perp_by_date(perps_raw)
    fronts: dict[str, list[dict[str, Any] | None]] = {}
    for ac in ("Si", "CNY", "GOLD", "MIX"):
        f, _ = build_front_schedule(series_data[ac], calendar)
        fronts[ac] = f

    start_idx = next(i for i, dt in enumerate(calendar) if dt >= HOLDOUT_START)
    end_idx = len(calendar) - 1

    equity = Decimal("10000000")
    cost_rate = Decimal("0.0006")
    margin_rate = Decimal("0.20")
    positions: dict[str, dict[str, Any]] = {p: {"dir": 0, "perp": None, "hedges": {}} for p in PAIR_SPECS}

    def pair_tradable(p_name: str, idx: int) -> bool:
        dt_loc = calendar[idx]
        spec = PAIR_SPECS[p_name]
        if not is_valid_perp_bar(perp_by_date[spec["perp"]].get(dt_loc)):
            return False
        for h_ac in spec["hedges"]:
            c_h = fronts[h_ac][idx]
            if c_h is None or not is_valid_bar(c_h["by_date"].get(dt_loc)):
                return False
        return True

    for t in range(start_idx, end_idx + 1):
        dt = calendar[t]
        eq_prev = equity

        if t > start_idx:
            margin_prev = Decimal("0")
            for pp in positions.values():
                abs_p = abs(pp["perp"]["qty"]) * pp["perp"]["last_close"] * pp["perp"]["last_mult"] if pp["perp"] else Decimal("0")
                abs_hs = [abs(h["qty"]) * h["last_close"] * h["last_mult"] for h in pp["hedges"].values()]
                one_leg = max([abs_p] + abs_hs) if (abs_p > 0 or abs_hs) else Decimal("0")
                margin_prev += margin_rate * one_leg
            free_cash = max(Decimal("0"), eq_prev - margin_prev)
            delta_days = (date.fromisoformat(calendar[t]) - date.fromisoformat(calendar[t - 1])).days
            rf_ret = (d(rusfar_pct[t - 1]) / Decimal("100")) * (Decimal(delta_days) / Decimal("365"))
            equity += free_cash * rf_ret

        rebal = is_new_week(calendar, t, start_idx)
        target_dirs: dict[str, int] = {}
        target_notionals: dict[str, Decimal] = {}
        if rebal:
            avail = [p for p in PAIR_SPECS if pair_tradable(p, t)]
            ready: list[str] = []
            for p in avail:
                info = compute_pair_edge(p, t - 1, calendar, rusfar_pct, perp_by_date, fronts, w_star)
                if info is None:
                    continue
                ready.append(p)
                if info["hold"]:
                    target_dirs[p] = positions[p]["dir"]
                else:
                    edge = info["edge"]
                    target_dirs[p] = 1 if edge > tau_star else (-1 if edge < -tau_star else 0)
            k_elig = Decimal(len(ready))
            for p in PAIR_SPECS:
                dn = target_dirs.get(p, 0)
                target_notionals[p] = (eq_prev / k_elig) if (k_elig > 0 and dn != 0) else Decimal("0")

        for pair_name, spec in PAIR_SPECS.items():
            p_state = positions[pair_name]
            p_sec = spec["perp"]
            p_row = perp_by_date[p_sec].get(dt)
            if not is_valid_perp_bar(p_row):
                continue
            assert p_row is not None

            if rebal:
                new_dir = target_dirs.get(pair_name, p_state["dir"])
                p_state["dir"] = new_dir
                n_pair = target_notionals.get(pair_name, Decimal("0"))
            else:
                new_dir = p_state["dir"]
                n_pair = Decimal("0")

            # Perpetual leg
            p_pos = p_state["perp"]
            close_p = d(p_row["CLOSE"])
            mult_p = mult_dec(p_row)
            swap_p = d(p_row["SWAPRATE"])
            div_p = imoexdiv.get(dt, Decimal("0")) if spec["has_div"] else Decimal("0")

            if not rebal:
                if p_pos is not None:
                    q = p_pos["qty"]
                    equity += q * (close_p - p_pos["last_close"] - swap_p + div_p) * mult_p
                    p_pos["last_close"] = close_p
                    p_pos["last_mult"] = mult_p
            else:
                open_p = d(p_row["OPEN"])
                old_q = p_pos["qty"] if p_pos is not None else Decimal("0")
                t_np = Decimal(-new_dir) * n_pair
                new_q = t_np / (open_p * mult_p) if t_np != 0 else Decimal("0")
                vm_gap = old_q * (open_p - p_pos["last_close"]) * mult_p if p_pos is not None else Decimal("0")
                vm_dv = old_q * div_p * mult_p if p_pos is not None else Decimal("0")
                vm_intra = new_q * (close_p - open_p) * mult_p
                vm_sw = -new_q * swap_p * mult_p
                cost = abs((new_q - old_q) * open_p * mult_p) * cost_rate
                equity += vm_gap + vm_dv + vm_intra + vm_sw - cost
                if new_q == 0:
                    p_state["perp"] = None
                else:
                    p_state["perp"] = {"secid": p_sec, "qty": new_q, "last_close": close_p, "last_mult": mult_p}

            # Hedge leg(s)
            for h_ac in spec["hedges"]:
                h_pos = p_state["hedges"].get(h_ac)
                c_curr = fronts[h_ac][t]
                row_curr = c_curr["by_date"].get(dt) if c_curr is not None else None
                if c_curr is None or not is_valid_bar(row_curr):
                    continue
                assert row_curr is not None
                close_q = d(row_curr["CLOSE"])
                mult_q = mult_dec(row_curr)
                rolled = h_pos is not None and h_pos["secid"] != c_curr["secid"]
                if not rebal and not rolled:
                    if h_pos is not None:
                        equity += h_pos["qty"] * (close_q - h_pos["last_close"]) * mult_q
                        h_pos["last_close"] = close_q
                        h_pos["last_mult"] = mult_q
                    continue
                open_q = d(row_curr["OPEN"])
                old_q = h_pos["qty"] if h_pos is not None else Decimal("0")
                if h_pos is not None:
                    if rolled:
                        row_old = h_pos["contract"]["by_date"].get(dt)
                        assert row_old is not None and is_valid_bar(row_old)
                        open_old = d(row_old["OPEN"])
                        mult_old = mult_dec(row_old)
                        vm_gap = old_q * (open_old - h_pos["last_close"]) * mult_old
                        old_n = old_q * open_old * mult_old
                    else:
                        vm_gap = old_q * (open_q - h_pos["last_close"]) * mult_q
                        old_n = old_q * open_q * mult_q
                else:
                    vm_gap = Decimal("0")
                    old_n = Decimal("0")

                if rebal:
                    t_nq = Decimal(new_dir) * n_pair
                    new_q = t_nq / (open_q * mult_q) if t_nq != 0 else Decimal("0")
                else:
                    new_q = old_n / (open_q * mult_q)

                turn = (abs(old_n) + abs(new_q * open_q * mult_q)) if rolled else abs((new_q - old_q) * open_q * mult_q)
                cost = turn * cost_rate
                vm_intra = new_q * (close_q - open_q) * mult_q
                equity += vm_gap + vm_intra - cost
                if new_q == 0:
                    p_state["hedges"].pop(h_ac, None)
                else:
                    p_state["hedges"][h_ac] = {
                        "secid": c_curr["secid"],
                        "contract": c_curr,
                        "qty": new_q,
                        "last_close": close_q,
                        "last_mult": mult_q,
                    }

    rep_eq = Decimal(str(reported["finalEquityRub"]))
    diff = abs(equity - rep_eq)
    print(f"Decimal verified equity: {equity:.4f} RUB | Reported: {rep_eq:.2f} RUB | Diff: {diff:.6f} RUB")
    if diff > Decimal("0.05"):
        raise AssertionError(f"Decimal verification mismatch: {diff} RUB > 0.05 RUB")
    print("H13c independent Decimal verification PASSED.")


if __name__ == "__main__":
    h13_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    h13c_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("tmp/h13c")
    results_path = Path(sys.argv[3]) if len(sys.argv) > 3 else Path("docs/research/h13c-results.json")
    verify_h13c(h13_dir, h13c_dir, results_path)
