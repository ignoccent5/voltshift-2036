from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from backend.simulator import AssetConfig, load_scenarios, run_simulation

app = FastAPI(title="VoltShift 2036 API", version="0.1.0")
SCENARIOS = load_scenarios()


class SimRequest(BaseModel):
    scenario_id: str = Field(default="clear_summer", description="Scenario key from scenarios.json")
    battery_kwh: float = Field(default=400.0, ge=0.0, le=5000.0)
    battery_max_kw: float = Field(default=150.0, ge=0.0, le=2500.0)
    soc_init_frac: float = Field(default=0.40, ge=0.0, le=1.0)
    soc_min_frac: float = Field(default=0.15, ge=0.0, le=0.5)
    soc_max_frac: float = Field(default=0.90, ge=0.5, le=1.0)
    round_trip_eff: float = Field(default=0.90, ge=0.5, le=1.0)
    flex_shift_fraction: float = Field(default=0.35, ge=0.0, le=0.8)
    peak_penalty_inr_per_kw: float = Field(default=180.0, ge=0.0, le=2000.0)


@app.get("/health")
def health():
    return {"status": "ok", "scenarios": list(SCENARIOS.keys())}


@app.post("/simulate")
def simulate(req: SimRequest):
    if req.scenario_id not in SCENARIOS:
        raise HTTPException(status_code=404, detail=f"Unknown scenario '{req.scenario_id}'")
    cfg = AssetConfig(
        battery_kwh=req.battery_kwh,
        battery_max_kw=req.battery_max_kw,
        soc_init_frac=req.soc_init_frac,
        soc_min_frac=min(req.soc_min_frac, req.soc_max_frac - 0.05),
        soc_max_frac=req.soc_max_frac,
        round_trip_eff=req.round_trip_eff,
        flex_shift_fraction=req.flex_shift_fraction,
        peak_penalty_inr_per_kw=req.peak_penalty_inr_per_kw,
    )
    return run_simulation(SCENARIOS[req.scenario_id], cfg)
