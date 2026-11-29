from __future__ import annotations

import sys
from pathlib import Path
import pandas as pd
import streamlit as st

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.simulator import AssetConfig, load_scenarios, run_simulation

st.set_page_config(page_title="VoltShift 2036", page_icon="⚡", layout="wide")

st.title("⚡ VoltShift 2036 — Evening Ramp & Curtailment Orchestrator")
st.caption("BUILD 2036 Climate & Clean Energy Prototype • Offline Deterministic Simulation")

scenarios = load_scenarios()
scenario_keys = list(scenarios.keys())

with st.sidebar:
    st.header("1. Scenario & Grid Profile")
    selected_key = st.selectbox(
        "24-Hour Scenario",
        options=scenario_keys,
        format_func=lambda k: scenarios[k]["name"],
    )
    st.info(scenarios[selected_key]["description"])

    st.header("2. Storage & Flexible Load")
    battery_kwh = st.slider("Battery Capacity (kWh)", 0, 1200, 400, step=25)
    battery_max_kw = st.slider("Max Charge/Discharge (kW)", 0, 500, 150, step=10)
    flex_shift_pct = st.slider("Shiftable Load Band (±%)", 0, 60, 35, step=5)
    round_trip_eff_pct = st.slider("Round-Trip Efficiency (%)", 70, 98, 90, step=1)
    soc_min_pct = st.slider("Min SoC Floor (%)", 5, 30, 15, step=5)
    soc_max_pct = st.slider("Max SoC Cap (%)", 70, 100, 90, step=5)

cfg = AssetConfig(
    battery_kwh=float(battery_kwh),
    battery_max_kw=float(battery_max_kw),
    soc_min_frac=soc_min_pct / 100.0,
    soc_max_frac=max(soc_max_pct / 100.0, soc_min_pct / 100.0 + 0.10),
    round_trip_eff=round_trip_eff_pct / 100.0,
    flex_shift_fraction=flex_shift_pct / 100.0,
)

result = run_simulation(scenarios[selected_key], cfg)
kpis = result["kpis"]
series = result["series"]

col1, col2, col3, col4 = st.columns(4)
col1.metric("Evening Peak Shaved", f"{kpis['peak_shaved_kw']} kW", f"-{kpis['peak_shaved_pct']}%")
col2.metric("Curtailment Avoided", f"{kpis['curtailment_avoided_kwh']} kWh")
col3.metric("Daily Cost Saved", f"₹{kpis['cost_saved_inr']:,.0f}")
col4.metric("Avoided CO₂e", f"{kpis['co2_avoided_kg']} kg")

st.subheader("24-Hour Net Grid Import: Baseline vs. Orchestrated")
load_df = pd.DataFrame({
    "Hour": series["hours"],
    "Baseline Grid Import (kW)": series["baseline_net_load_kw"],
    "Orchestrated Grid Import (kW)": series["optimized_net_load_kw"],
    "Solar Generation (kW)": series["solar_kw"],
}).set_index("Hour")
st.line_chart(load_df)

c_left, c_right = st.columns(2)
with c_left:
    st.subheader("Battery State of Charge (SoC %)")
    soc_df = pd.DataFrame({"Hour": series["hours"], "SoC (%)": series["soc_pct"]}).set_index("Hour")
    st.line_chart(soc_df)

with c_right:
    st.subheader("Flexible Load Schedule (kW)")
    flex_df = pd.DataFrame({
        "Hour": series["hours"],
        "Baseline Flex Load (kW)": series["baseline_flex_kw"],
        "Orchestrated Flex Load (kW)": series["optimized_flex_kw"],
    }).set_index("Hour")
    st.line_chart(flex_df)

st.subheader("Why This Action — Constraint & Tariff Decision Trace")
trace_df = pd.DataFrame(result["decision_trace"])
st.dataframe(trace_df, use_container_width=True, hide_index=True)
