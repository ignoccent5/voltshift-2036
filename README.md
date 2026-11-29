# VoltShift 2036 — Evening Ramp & Midday Curtailment Orchestrator

Built for the **BUILD 2036** Climate & Clean Energy track at the **TiE Global Summit**.

## What It Does
VoltShift 2036 models a 24-hour commercial/industrial microgrid or facility (cold storage, HVAC, depot EV charging) paired with solar PV and battery energy storage (BESS). It optimizes battery charge/discharge and flexible load shifting across hourly solar irradiance, baseline demand, and time-of-use (ToU) tariffs while enforcing hard physical constraints:
- Battery State of Charge (`SoC`) bounds (`soc_min` to `soc_max`)
- Charge/discharge power caps and round-trip efficiency (`eta_rt`)
- Flexible/shiftable load window bounds (`flex_min_kw` to `flex_max_kw` with daily/window energy conservation)
- Plain-English **Why This Action** decision trace for every hour

## Repo Structure
```text
voltshift-2036/
├── README.md
├── requirements.txt
├── .gitignore
├── data/
│   └── scenarios.json
├── backend/
│   ├── __init__.py
│   ├── simulator.py
│   └── app.py
└── frontend/
    └── streamlit_app.py
```

## Quick Start (Offline / Local Demo)
```bash
cd voltshift-2036
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run frontend/streamlit_app.py
```

### Optional FastAPI Backend
```bash
uvicorn backend.app:app --reload --port 8000
```
