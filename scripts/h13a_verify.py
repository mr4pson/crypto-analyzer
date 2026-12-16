"""Independent verification of H13a holdout results from raw JSON snapshots."""

from __future__ import annotations

import json
import math
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from h13 import HOLDOUT_START, build_forts_calendar, build_front_schedule, is_valid_bar, row_to_dict
from h13_data import DATED_SERIES
from h13a import (
    BASE_COST_BPS,
    STRESS_COST_BPS,
    build_rusfar_series,
    build_signal_series,
    compute_rf_daily_returns,
    compute_signal_and_vol,
    compute_target_notionals,
    is_new_week,
    row_multiplier,
)


def main() -> None:
    data_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("tmp/h13")
    res_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("docs/research/h13a-results.json")
    saved = json.loads(res_path.read_text(encoding="utf-8"))

    # Independently recompute RUSFAR compound return and verify selected holdout equity using Decimal cash ledger
    benchmarks = json.loads((data_dir / "benchmarks.json").read_text(encoding="utf-8"))
    perps = json.loads((data_dir / "perpetuals.json").read_text(encoding="utf-8"))
    series_data = {ac: json.loads((data_dir / f"series_{ac}.json").read_text(encoding="utf-8")) for ac in DATED_SERIES}

    cal = build_forts_calendar(series_data, perps)
    rusfar = build_rusfar_series(benchmarks, cal)
    rf_daily = compute_rf_daily_returns(cal, rusfar)
    ho_idx = next(i for i, d in enumerate(cal) if d >= HOLDOUT_START)

    # Check RUSFAR compound return
    rf_eq = Decimal("1")
    for t in range(ho_idx + 1, len(cal)):
        dd = (date.fromisoformat(cal[t]) - date.fromisoformat(cal[t - 1])).days
        rf_eq *= Decimal("1") + (Decimal(str(rusfar[t - 1])) / Decimal("100")) * Decimal(dd) / Decimal("365")
    rf_pct = float((rf_eq - Decimal("1")) * Decimal("100"))
    saved_rf = saved["holdout"]["benchmarksStress"]["RUSFAR"]["totalReturnPct"]
    assert abs(rf_pct - saved_rf) < 1e-3, f"RUSFAR mismatch: {rf_pct} vs {saved_rf}"

    # Independent Decimal-ledger pass for selected config at stress cost
    L = saved["selectedConfig"]["lookback"]
    tv = saved["selectedConfig"]["targetVol"]
    fronts = {ac: build_front_schedule(series_data[ac], cal)[0] for ac in DATED_SERIES}
    sigs = {ac: build_signal_series(fronts[ac], cal) for ac in DATED_SERIES}

    eq = Decimal("10000000")
    pos: dict[str, tuple[str, dict, Decimal, Decimal, Decimal]] = {}
    cost_rate = Decimal(str(STRESS_COST_BPS)) / Decimal("10000")
    for t in range(ho_idx, len(cal)):
        dt = cal[t]
        eq_prev = eq
        if t > ho_idx:
            gross_prev = sum((abs(q) * lc * lm for _, _, q, lc, lm in pos.values()), Decimal("0"))
            free = max(Decimal("0"), eq_prev - Decimal("0.20") * gross_prev)
            eq += free * Decimal(str(rf_daily[t]))

        rebal = is_new_week(cal, t, ho_idx)
        targets: dict[str, Decimal] = {}
        if rebal:
            dirs = {}
            vols = {}
            for ac, (sr, lr) in sigs.items():
                sv = compute_signal_and_vol(sr, lr, t - 1, L)
                if sv is not None:
                    dirs[ac], vols[ac] = sv
            t_float = compute_target_notionals(float(eq_prev), dirs, vols, tv)
            targets = {k: Decimal(str(v)) for k, v in t_float.items()}

        for ac, fl in fronts.items():
            c_curr = fl[t]
            row = c_curr["by_date"].get(dt)
            assert is_valid_bar(row)
            o_c = Decimal(str(row["OPEN"]))
            cl_c = Decimal(str(row["CLOSE"]))
            m_c = Decimal(str(row_multiplier(row)))
            p = pos.get(ac)
            rolled = p is not None and p[0] != c_curr["secid"]
            if not rebal and not rolled:
                if p is not None:
                    eq += p[2] * (cl_c - p[3]) * m_c
                    pos[ac] = (p[0], p[1], p[2], cl_c, m_c)
                continue
            old_q = p[2] if p is not None else Decimal("0")
            if p is not None:
                if rolled:
                    ro = p[1]["by_date"][dt]
                    oo = Decimal(str(ro["OPEN"]))
                    mo = Decimal(str(row_multiplier(ro)))
                    vm_gap = old_q * (oo - p[3]) * mo
                    old_not = old_q * oo * mo
                else:
                    vm_gap = old_q * (o_c - p[3]) * m_c
                    old_not = old_q * o_c * m_c
            else:
                vm_gap = Decimal("0")
                old_not = Decimal("0")
            new_q = (targets.get(ac, Decimal("0")) / (o_c * m_c)) if rebal else (old_not / (o_c * m_c))
            turn = (abs(old_not) + abs(new_q * o_c * m_c)) if rolled else abs((new_q - old_q) * o_c * m_c)
            cost = turn * cost_rate
            vm_in = new_q * (cl_c - o_c) * m_c
            eq += vm_gap + vm_in - cost
            if new_q == 0:
                pos.pop(ac, None)
            else:
                pos[ac] = (c_curr["secid"], c_curr, new_q, cl_c, m_c)

    saved_eq = saved["holdout"]["candidateStress"]["finalEquityRub"]
    diff_rub = abs(float(eq) - saved_eq)
    assert diff_rub < 1.0, f"Final equity mismatch: Decimal={float(eq):.2f} vs saved={saved_eq:.2f}"
    print(f"H13a independent Decimal verification PASSED: RUSFAR={rf_pct:.4f}%, equity={float(eq):.2f} RUB (diff={diff_rub:.6f} RUB)")


if __name__ == "__main__":
    main()
