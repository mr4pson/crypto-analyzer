"""Independent Decimal verifier for the H14 primary holdout run (`stress20bps`)."""

from __future__ import annotations

import json
import sys
from datetime import date
from decimal import Decimal, getcontext
from pathlib import Path
from typing import Any

from h14 import (
    ALL_SLOTS,
    RISKY_ASSETS,
    build_h14_dataset,
    compute_monthly_target_weights,
    is_new_month,
)

getcontext().prec = 28


def d(x: float | int | str) -> Decimal:
    return Decimal(str(x))


def verify_h14(data_dir: Path, results_path: Path) -> None:
    results = json.loads(results_path.read_text(encoding="utf-8"))
    mode_star = str(results["selectedOnDev"]["mode"])
    lb_star = int(results["selectedOnDev"]["lookbackMonths"])
    reported = results["holdoutCandidate"]["stress20bps"]

    ds = build_h14_dataset(data_dir)
    cal = ds["calendar"]
    rate_pct = ds["ratePct"]
    raw_closes = ds["rawCloses"]
    ffill_closes = ds["ffillCloses"]
    cash_index = ds["cashIndex"]
    start_idx = ds["holdoutIdx"]
    end_idx = len(cal) - 1

    cost_rate = Decimal("0.0020")  # 20 bps/side stress
    vals: dict[str, Decimal] = {s: (Decimal("10000000") if s == "CASH" else Decimal("0")) for s in ALL_SLOTS}
    last_px: dict[str, Decimal | None] = {
        a: (d(ffill_closes[a][start_idx - 1]) if ffill_closes[a][start_idx - 1] is not None else None)
        for a in RISKY_ASSETS
    }

    for t in range(start_idx, end_idx + 1):
        if t > start_idx:
            delta_days = (date.fromisoformat(cal[t]) - date.fromisoformat(cal[t - 1])).days
            rf_ret = (d(rate_pct[t - 1]) / Decimal("100")) * (Decimal(delta_days) / Decimal("365"))
            vals["CASH"] += vals["CASH"] * rf_ret
            for a in RISKY_ASSETS:
                px_now_f = raw_closes[a][t]
                if px_now_f is not None:
                    px_now = d(px_now_f)
                    if vals[a] > 0 and last_px[a] is not None and last_px[a] > 0:
                        vals[a] *= px_now / last_px[a]
                    last_px[a] = px_now
        else:
            for a in RISKY_ASSETS:
                if raw_closes[a][t] is not None:
                    last_px[a] = d(raw_closes[a][t])

        if is_new_month(cal, t, start_idx):
            t_w_f = compute_monthly_target_weights(t - 1, ffill_closes, cash_index, mode_star, lb_star)
            t_w = {s: d(t_w_f[s]) for s in ALL_SLOTS}
            trad = {a: (raw_closes[a][t] is not None) for a in RISKY_ASSETS}

            total_eq = sum(vals.values(), Decimal("0"))
            frozen = {a: vals[a] for a in RISKY_ASSETS if not trad[a] and vals[a] > 0}
            avail_eq = max(Decimal("0"), total_eq - sum(frozen.values(), Decimal("0")))
            adj_w: dict[str, Decimal] = {s: Decimal("0") for s in ALL_SLOTS}
            for a in RISKY_ASSETS:
                if a in frozen:
                    continue
                if trad[a]:
                    adj_w[a] = t_w[a]
                else:
                    adj_w["CASH"] += t_w[a]
            adj_w["CASH"] += t_w["CASH"]

            w_sum = sum(adj_w.values(), Decimal("0"))
            new_vals = {s: Decimal("0") for s in ALL_SLOTS}
            for a, fv in frozen.items():
                new_vals[a] = fv
            if w_sum > 0 and avail_eq > 0:
                for s, w in adj_w.items():
                    if s not in frozen:
                        new_vals[s] = avail_eq * (w / w_sum)
            else:
                new_vals["CASH"] += avail_eq

            turn = sum((abs(new_vals[s] - vals[s]) for s in ALL_SLOTS), Decimal("0"))
            cost = turn * cost_rate
            eq_b = sum(new_vals.values(), Decimal("0"))
            if eq_b > 0 and cost > 0:
                sc = (eq_b - cost) / eq_b
                vals = {s: v * sc for s, v in new_vals.items()}
            else:
                vals = new_vals

    final_eq = sum(vals.values(), Decimal("0"))
    rep_eq = Decimal(str(reported["finalEquityRub"]))
    diff = abs(final_eq - rep_eq)
    print(f"Decimal verified equity: {final_eq:.4f} RUB | Reported: {rep_eq:.2f} RUB | Diff: {diff:.6f} RUB")
    if diff > Decimal("0.05"):
        raise AssertionError(f"Decimal verification mismatch: {diff} RUB > 0.05 RUB")
    print("H14 independent Decimal verification PASSED.")


if __name__ == "__main__":
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h14")
    results_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h14-results.json")
    verify_h14(data_dir, results_path)
