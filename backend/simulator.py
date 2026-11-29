from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Dict, List, Any
import numpy as np
from scipy.optimize import linprog


@dataclass
class AssetConfig:
    battery_kwh: float = 400.0
    battery_max_kw: float = 150.0
    soc_init_frac: float = 0.40
    soc_min_frac: float = 0.15
    soc_max_frac: float = 0.90
    round_trip_eff: float = 0.90
    flex_shift_fraction: float = 0.35
    peak_penalty_inr_per_kw: float = 180.0


def load_scenarios(path: str | Path | None = None) -> Dict[str, Any]:
    if path is None:
        path = Path(__file__).resolve().parent.parent / "data" / "scenarios.json"
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _generate_decision_traces(
    hours: List[int],
    solar: np.ndarray,
    base_load: np.ndarray,
    flex_orig: np.ndarray,
    flex_opt: np.ndarray,
    charge_kw: np.ndarray,
    discharge_kw: np.ndarray,
    soc_kwh: np.ndarray,
    tariff: np.ndarray,
    cfg: AssetConfig,
) -> List[Dict[str, Any]]:
    traces: List[Dict[str, Any]] = []
    soc_pct = (soc_kwh / max(cfg.battery_kwh, 1e-6)) * 100.0
    for t in hours:
        h_label = f"{t:02d}:00"
        delta_flex = float(flex_opt[t] - flex_orig[t])
        chg = float(charge_kw[t])
        dis = float(discharge_kw[t])
        net_bess = chg - dis

        if dis > 1.0:
            reason = (
                f"Discharged {dis:.1f} kW to shave peak/high tariff (INR {tariff[t]:.2f}/kWh); "
                f"SoC at {soc_pct[t]:.0f}% (floor {cfg.soc_min_frac*100:.0f}%)."
            )
            action = "DISCHARGE_BESS"
        elif chg > 1.0:
            src = "solar surplus" if solar[t] > base_load[t] * 0.6 else "low-tariff window"
            reason = (
                f"Charged {chg:.1f} kW from {src} (INR {tariff[t]:.2f}/kWh); "
                f"SoC at {soc_pct[t]:.0f}% (cap {cfg.soc_max_frac*100:.0f}%)."
            )
            action = "CHARGE_BESS"
        elif delta_flex > 1.0:
            reason = (
                f"Shifted +{delta_flex:.1f} kW flexible load into {h_label} (tariff INR {tariff[t]:.2f}/kWh) "
                f"to ease later peak stress."
            )
            action = "SHIFT_LOAD_UP"
        elif delta_flex < -1.0:
            reason = (
                f"Deferred {abs(delta_flex):.1f} kW flexible load out of {h_label} (tariff INR {tariff[t]:.2f}/kWh) "
                f"within comfort/service bounds."
            )
            action = "DEFER_LOAD"
        else:
            reason = f"Held steady at {soc_pct[t]:.0f}% SoC; constraints balanced."
            action = "HOLD"

        traces.append({
            "hour": h_label,
            "action": action,
            "charge_kw": round(chg, 2),
            "discharge_kw": round(dis, 2),
            "flex_delta_kw": round(delta_flex, 2),
            "soc_pct": round(float(soc_pct[t]), 1),
            "tariff_inr_kwh": round(float(tariff[t]), 2),
            "reason": reason,
        })
    return traces


def run_simulation(scenario: Dict[str, Any], cfg: AssetConfig) -> Dict[str, Any]:
    T = 24
    hours = list(range(T))
    solar = np.asarray(scenario["solar_kw"], dtype=float)
    base_load = np.asarray(scenario["base_load_kw"], dtype=float)
    flex_orig = np.asarray(scenario["flex_load_kw"], dtype=float)
    tariff = np.asarray(scenario["tariff_inr_per_kwh"], dtype=float)
    co2_factor = float(scenario.get("grid_co2_kg_per_kwh", 0.72))

    # Baseline (unoptimized: all flexible load stays on original schedule, no BESS dispatch)
    baseline_gross_load = base_load + flex_orig
    baseline_grid_import = np.maximum(0.0, baseline_gross_load - solar)
    baseline_curtailment = np.maximum(0.0, solar - baseline_gross_load)
    baseline_energy_cost = float(np.sum(baseline_grid_import * tariff))
    baseline_peak_kw = float(np.max(baseline_grid_import))
    baseline_total_cost = baseline_energy_cost + cfg.peak_penalty_inr_per_kw * (baseline_peak_kw * 0.1)

    # Decision variables vector x of length 4*T:
    # [0..23]: c_t (charge kW)
    # [24..47]: d_t (discharge kW)
    # [48..71]: f_t (scheduled flexible load kW)
    # [72..95]: g_t (net grid import kW >= 0)
    # Plus 1 scalar variable at index 96: p_max (peak grid import kW)
    n_vars = 4 * T + 1
    eta_c = np.sqrt(cfg.round_trip_eff)
    eta_d = np.sqrt(cfg.round_trip_eff)

    # Objective: minimize sum(tariff_t * g_t) + small tie-breaker on charge/discharge + peak proxy
    c_obj = np.zeros(n_vars)
    c_obj[0:T] = 0.02
    c_obj[T:2*T] = 0.02
    c_obj[2*T:3*T] = 0.0
    c_obj[3*T:4*T] = tariff
    c_obj[4*T] = cfg.peak_penalty_inr_per_kw * 0.15

    # Bounds
    bounds = []
    # c_t
    for _ in range(T):
        bounds.append((0.0, cfg.battery_max_kw))
    # d_t
    for _ in range(T):
        bounds.append((0.0, cfg.battery_max_kw))
    # f_t
    flex_min = flex_orig * (1.0 - cfg.flex_shift_fraction)
    flex_max = flex_orig * (1.0 + cfg.flex_shift_fraction)
    for t in range(T):
        bounds.append((float(flex_min[t]), float(flex_max[t])))
    # g_t
    for _ in range(T):
        bounds.append((0.0, None))
    # p_max
    bounds.append((0.0, None))

    # Equality constraints:
    # 1) Energy balance per hour t: g_t - c_t + d_t - f_t = base_load[t] - solar[t]
    # 2) Total flexible load conservation over 24h: sum(f_t) = sum(flex_orig)
    A_eq = np.zeros((T + 1, n_vars))
    b_eq = np.zeros(T + 1)
    for t in range(T):
        A_eq[t, t] = -1.0          # -c_t
        A_eq[t, T + t] = 1.0      # +d_t
        A_eq[t, 2 * T + t] = -1.0 # -f_t
        A_eq[t, 3 * T + t] = 1.0  # +g_t
        b_eq[t] = base_load[t] - solar[t]

    A_eq[T, 2 * T : 3 * T] = 1.0
    b_eq[T] = float(np.sum(flex_orig))

    # Inequality constraints (A_ub @ x <= b_ub):
    # 1) SoC upper bound for t=0..T-1:
    #    soc_t = soc_init + sum_{k<=t} (eta_c * c_k - (1/eta_d) * d_k) <= soc_max
    # 2) SoC lower bound for t=0..T-1:
    #    -soc_t <= -soc_min
    # 3) Peak definition: g_t - p_max <= 0 for all t
    soc_init = cfg.battery_kwh * cfg.soc_init_frac
    soc_min = cfg.battery_kwh * cfg.soc_min_frac
    soc_max = cfg.battery_kwh * cfg.soc_max_frac

    A_ub = np.zeros((3 * T, n_vars))
    b_ub = np.zeros(3 * T)

    for t in range(T):
        for k in range(t + 1):
            A_ub[t, k] = eta_c
            A_ub[t, T + k] = -1.0 / eta_d
        b_ub[t] = soc_max - soc_init

        for k in range(t + 1):
            A_ub[T + t, k] = -eta_c
            A_ub[T + t, T + k] = 1.0 / eta_d
        b_ub[T + t] = soc_init - soc_min

        A_ub[2 * T + t, 3 * T + t] = 1.0
        A_ub[2 * T + t, 4 * T] = -1.0
        b_ub[2 * T + t] = 0.0

    res = linprog(c_obj, A_ub=A_ub, b_ub=b_ub, A_eq=A_eq, b_eq=b_eq, bounds=bounds, method="highs")

    if res.success and res.x is not None:
        x = res.x
        charge_kw = np.clip(x[0:T], 0.0, cfg.battery_max_kw)
        discharge_kw = np.clip(x[T:2*T], 0.0, cfg.battery_max_kw)
        flex_opt = np.clip(x[2*T:3*T], flex_min, flex_max)
        opt_grid_import = np.maximum(0.0, x[3*T:4*T])
    else:
        # Safe deterministic fallback if infeasible at extreme slider inputs
        charge_kw = np.zeros(T)
        discharge_kw = np.zeros(T)
        flex_opt = flex_orig.copy()
        opt_grid_import = np.maximum(0.0, base_load + flex_opt - solar)

    soc_kwh = np.zeros(T)
    curr_soc = soc_init
    for t in range(T):
        curr_soc = np.clip(
            curr_soc + eta_c * charge_kw[t] - (1.0 / eta_d) * discharge_kw[t],
            soc_min,
            soc_max,
        )
        soc_kwh[t] = curr_soc

    opt_gross_load = base_load + flex_opt
    opt_curtailment = np.maximum(0.0, solar - (opt_gross_load + charge_kw))
    opt_energy_cost = float(np.sum(opt_grid_import * tariff))
    opt_peak_kw = float(np.max(opt_grid_import))
    opt_total_cost = opt_energy_cost + cfg.peak_penalty_inr_per_kw * (opt_peak_kw * 0.1)

    peak_shaved_kw = max(0.0, baseline_peak_kw - opt_peak_kw)
    peak_shaved_pct = (peak_shaved_kw / max(baseline_peak_kw, 1e-6)) * 100.0
    curtailment_avoided_kwh = max(0.0, float(np.sum(baseline_curtailment) - np.sum(opt_curtailment)))
    cost_saved_inr = max(0.0, baseline_total_cost - opt_total_cost)
    grid_import_reduced_kwh = max(0.0, float(np.sum(baseline_grid_import) - np.sum(opt_grid_import)))
    co2_avoided_kg = grid_import_reduced_kwh * co2_factor

    traces = _generate_decision_traces(
        hours=hours,
        solar=solar,
        base_load=base_load,
        flex_orig=flex_orig,
        flex_opt=flex_opt,
        charge_kw=charge_kw,
        discharge_kw=discharge_kw,
        soc_kwh=soc_kwh,
        tariff=tariff,
        cfg=cfg,
    )

    return {
        "scenario_name": scenario.get("name", "Custom"),
        "config": asdict(cfg),
        "kpis": {
            "baseline_peak_kw": round(baseline_peak_kw, 2),
            "optimized_peak_kw": round(opt_peak_kw, 2),
            "peak_shaved_kw": round(peak_shaved_kw, 2),
            "peak_shaved_pct": round(peak_shaved_pct, 1),
            "curtailment_avoided_kwh": round(curtailment_avoided_kwh, 2),
            "cost_saved_inr": round(cost_saved_inr, 2),
            "co2_avoided_kg": round(co2_avoided_kg, 2),
            "solver_status": "optimal" if res.success else "fallback",
        },
        "series": {
            "hours": [f"{h:02d}:00" for h in hours],
            "solar_kw": [round(float(v), 2) for v in solar],
            "baseline_net_load_kw": [round(float(v), 2) for v in baseline_grid_import],
            "optimized_net_load_kw": [round(float(v), 2) for v in opt_grid_import],
            "baseline_flex_kw": [round(float(v), 2) for v in flex_orig],
            "optimized_flex_kw": [round(float(v), 2) for v in flex_opt],
            "charge_kw": [round(float(v), 2) for v in charge_kw],
            "discharge_kw": [round(float(v), 2) for v in discharge_kw],
            "soc_pct": [round(float((v / max(cfg.battery_kwh, 1e-6)) * 100.0), 1) for v in soc_kwh],
            "tariff_inr_kwh": [round(float(v), 2) for v in tariff],
        },
        "decision_trace": traces,
    }
