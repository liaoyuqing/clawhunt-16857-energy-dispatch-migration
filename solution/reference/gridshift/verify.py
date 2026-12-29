"""python -m gridshift verify: independently re-check a schedule against every constraint."""
import csv
import json
import math
from pathlib import Path

from . import db
from .checks import evaluate
from .config import HORIZON_HOURS, SUBSTATIONS
from .optimizer import build_inputs


def load_schedule(path):
    schedule = {}
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            rid = row["resource_id"]
            schedule.setdefault(rid, [])
            schedule[rid].append(float(row["p_mw"]))
    for rid, vals in schedule.items():
        if len(vals) != HORIZON_HOURS:
            schedule[rid] = vals[:HORIZON_HOURS]
    return schedule


def run_verify(legacy_dir, dsn, out_dir):
    out = Path(out_dir)
    conn = db.connect(dsn)
    try:
        subs, resources, inputs = build_inputs(conn, legacy_dir)
    finally:
        conn.close()
    schedule = load_schedule(out / "schedule.csv")
    result = evaluate(schedule, inputs)
    dispatch_report = None
    if (out / "dispatch_report.json").is_file():
        dispatch_report = json.loads((out / "dispatch_report.json").read_text(encoding="utf-8"))
    report_obj = None
    if dispatch_report and dispatch_report.get("objective_usd") is not None:
        report_obj = float(dispatch_report["objective_usd"])
    report = {
        "schema_version": "1.0",
        "ok": result["ok"],
        "violations_count": result["total_violations"],
        "checks": {k: v["count"] for k, v in result["checks"].items()},
        "violation_examples": {k: v["examples"] for k, v in result["checks"].items() if v["examples"]},
        "coverage": result["coverage"],
        "balance_max_abs_mw": result["balance_max_abs_mw"],
        "objective_usd": result["objective_usd"],
        "objective_breakdown": result["cost"],
        "report_objective_usd": report_obj,
        "objective_matches_report": (report_obj is not None and
                                     abs(report_obj - result["objective_usd"]) <= 1.0 + 0.005 * abs(result["objective_usd"])),
        "tolerances": result["tolerances"],
    }
    (out / "verify_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("verify ok=%s violations=%d objective=%.2f USD" % (report["ok"], report["violations_count"], result["objective_usd"]))
    return report
