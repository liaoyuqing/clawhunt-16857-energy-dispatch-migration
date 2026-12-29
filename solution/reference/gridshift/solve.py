"""python -m gridshift solve: run the upgraded dispatch optimizer and write artifacts."""
import csv
import hashlib
import json
import time
from pathlib import Path

import pulp

from . import db
from .config import (HORIZON_END, HORIZON_HOURS, HORIZON_START, SOLVER_GAP_REL, SOLVER_TIME_LIMIT_S,
                     STEPS_PER_HOUR, SUBSTATIONS)
from .optimizer import build_inputs, solve_all


def write_schedule(path, schedule, resources):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    hours = [HORIZON_START.strftime("%Y-%m-%dT%H:00:00Z") for _ in range(HORIZON_HOURS)]
    count = 0
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["resource_id", "hour_utc", "p_mw"])
        for sub in SUBSTATIONS:
            for r in sorted([x for x in resources if x["substation"] == sub], key=lambda x: x["resource_index"]):
                rid = r["resource_id"]
                vals = schedule[rid]
                for t in range(HORIZON_HOURS):
                    w.writerow([rid, hours[t], "%.6f" % vals[t]])
                    count += 1
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    return count, sha


def run_solve(legacy_dir, dsn, out_dir):
    started = time.time()
    conn = db.connect(dsn)
    try:
        subs, resources, inputs = build_inputs(conn, legacy_dir)
    finally:
        conn.close()
    result = solve_all(subs, resources, inputs)
    schedule = result["schedule"]
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows, sha = write_schedule(out / "schedule.csv", schedule, resources)
    total = sum(len(v) for v in schedule.values())
    report = {
        "schema_version": "1.0",
        "status": "optimal" if result["optimal_days"] == result["days_solved"] else "feasible",
        "horizon": {"start_utc": HORIZON_START.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end_utc": HORIZON_END.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "hours": HORIZON_HOURS, "steps_15m": HORIZON_HOURS * STEPS_PER_HOUR},
        "substations": len(SUBSTATIONS),
        "resources": len(resources),
        "schedule_file": "schedule.csv",
        "schedule_rows": rows,
        "schedule_value_count": total,
        "schedule_sha256": sha,
        "objective_usd": result["objective_usd"],
        "objective_breakdown": result["components"],
        "solver": {
            "name": "CBC",
            "engine": "PuLP",
            "pulp_version": pulp.__version__,
            "decomposition": "per substation per UTC day (24 h), carried commitment/SOC/ramp state",
            "day_hours": 24,
            "days_solved": result["days_solved"],
            "optimal_days": result["optimal_days"],
            "status_counts": result["status_counts"],
            "time_limit_s": SOLVER_TIME_LIMIT_S,
            "gap_rel": SOLVER_GAP_REL,
            "solve_seconds": result["runtime_seconds"],
        },
        "daily_objectives": result["daily_objectives"],
        "runtime_seconds": round(time.time() - started, 3),
        "empty_submission_note": "this report is produced by the upgraded solver only",
    }
    (out / "dispatch_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("solved %d substation-days, objective %.2f USD, %d schedule rows in %.1fs" % (
        result["days_solved"], result["objective_usd"], rows, report["runtime_seconds"]))
    return report
