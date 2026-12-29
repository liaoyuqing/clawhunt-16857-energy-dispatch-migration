"""Shared constants for the GridShift B4 task."""
import os
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
HORIZON_START = datetime(2026, 3, 20, 0, 0, tzinfo=UTC)
HORIZON_END = datetime(2026, 4, 19, 0, 0, tzinfo=UTC)
HORIZON_HOURS = int((HORIZON_END - HORIZON_START).total_seconds() // 3600)  # 720
STEPS_PER_HOUR = 4
STEP_MINUTES = 15
STEPS_15M = HORIZON_HOURS * STEPS_PER_HOUR  # 2880
HISTORY_START = datetime(2026, 3, 13, 0, 0, tzinfo=UTC)
HISTORY_HOURS = int((HORIZON_START - HISTORY_START).total_seconds() // 3600)  # 168

ZONES = {
    "sub-01": "Europe/Paris", "sub-02": "Europe/Paris", "sub-03": "Europe/Paris",
    "sub-04": "Europe/Paris", "sub-05": "Europe/Paris", "sub-06": "Europe/Paris",
    "sub-07": "America/Santiago", "sub-08": "America/Santiago", "sub-09": "America/Santiago",
    "sub-10": "America/Santiago", "sub-11": "America/Santiago", "sub-12": "America/Santiago",
}
SUBSTATIONS = ["sub-%02d" % i for i in range(1, 13)]
RESOURCE_TYPES = ("thermal", "wind", "solar", "battery", "tie")
BATTERY_ENERGY_HOURS = 4.0
DEFAULT_DSN = os.environ.get("GRIDSHIFT_DSN", "postgresql://gridshift@db:5432/gridshift")
DEFAULT_LEGACY_DIR = os.environ.get("GRIDSHIFT_LEGACY_DIR", "/app/legacy")
DEFAULT_OUT_DIR = os.environ.get("GRIDSHIFT_OUT_DIR", "/app/out")

# Solver tuning (documented in instruction.md)
DAY_HOURS = 24
SOLVER_TIME_LIMIT_S = 8
SOLVER_GAP_REL = 0.0
SOLVER_THREADS = 1
OFF_THRESHOLD_MW = 0.5

# Verifier tolerances
TOL = {
    "balance_mw": 0.05,
    "capacity_mw": 0.01,
    "min_output_mw": 0.02,
    "ramp_mw": 0.05,
    "reserve_mw": 0.05,
    "soc_mwh": 0.02,
    "tie_mw": 0.01,
    "cost_usd": 1.0,
}
