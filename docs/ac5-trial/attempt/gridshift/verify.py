"""Independent schedule verifier for GridShift."""
from __future__ import annotations

import csv
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .canonical import HORIZON_HOURS, HORIZON_START
from .inputs import load_inputs

UTC = timezone.utc

CHECKS = [
    "coverage", "demand_balance", "thermal_capacity", "thermal_min_output",
    "renewable_bounds", "battery_power", "battery_soc", "soc_terminal",
    "tie_limit", "ramp", "min_up_down", "reserve",
]


def _read_schedule(path, resources):
    expected = [r["resource_id"] for r in resources]
    expected_set = set(expected)
    vals = {rid: [0.0] * HORIZON_HOURS for rid in expected}
    seen = set()
    duplicates = 0
    unknown = 0
    invalid_hour = 0
    invalid_value = 0
    present = set()
    rows = 0
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rows += 1
            rid = (row.get("resource_id") or "").strip()
            hs = (row.get("hour_utc") or "").strip()
            ps = row.get("p_mw")
            if rid not in expected_set:
                unknown += 1
                continue
            try:
                h = datetime.strptime(hs, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
                idx = int((h - HORIZON_START).total_seconds() // 3600)
            except Exception:
                idx = -1
            if idx < 0 or idx >= HORIZON_HOURS:
                invalid_hour += 1
                continue
            try:
                p = float(ps)
            except Exception:
                invalid_value += 1
                continue
            if not math.isfinite(p):
                invalid_value += 1
                continue
            present.add(rid)
            key = (rid, idx)
            if key in seen:
                duplicates += 1
                continue
            seen.add(key)
            vals[rid][idx] = p
    missing = len(expected) * HORIZON_HOURS - len(seen)
    coverage_violations = missing + duplicates + unknown + invalid_hour + invalid_value
    return {
        "values": vals, "rows": rows, "present": len(present),
        "missing": missing, "duplicates": duplicates, "unknown": unknown,
        "invalid_hour": invalid_hour, "invalid_value": invalid_value,
        "coverage_violations": coverage_violations,
    }


def _min_up_down_violations(states, init_state, init_count, min_up, min_down):
    n = len(states)
    if n == 0:
        return 0
    violations = 0
    req_init = min_up if init_state == 1 else min_down
    if states[0] != init_state:
        if init_count < req_init:
            violations += 1
    t = 0
    prev_state = init_state
    while t < n:
        s = states[t]
        start = t
        while t < n and states[t] == s:
            t += 1
        run_len = t - start
        pre = init_count if (start == 0 and s == init_state) else 0
        if t < n:
            req = min_up if s == 1 else min_down
            if pre + run_len < req:
                violations += 1
        prev_state = s
    return violations


def verify(legacy_dir, dsn, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    subs, resources = load_inputs(legacy_dir, dsn)
    schedule_path = out / "schedule.csv"
    parsed = _read_schedule(schedule_path, resources)
    vals = parsed["values"]
    checks = {name: 0 for name in CHECKS}
    checks["coverage"] = parsed["coverage_violations"]
    balance_max_abs = 0.0
    breakdown = {"thermal_marginal": 0.0, "thermal_noload": 0.0, "thermal_startup": 0.0, "tie": 0.0}

    for sub in sorted(subs):
        data = subs[sub]
        res = data["resources"]
        thermals = [r for r in res if r["type"] == "thermal"]
        winds = [r for r in res if r["type"] == "wind"]
        solars = [r for r in res if r["type"] == "solar"]
        batteries = [r for r in res if r["type"] == "battery"]
        ties = [r for r in res if r["type"] == "tie"]
        # demand balance and reserve
        for h in range(HORIZON_HOURS):
            total = sum(vals[r["resource_id"]][h] for r in res)
            diff = abs(total - data["demand"][h])
            if diff > balance_max_abs:
                balance_max_abs = diff
            if diff > 0.05:
                checks["demand_balance"] += 1
            pmax_th = {r["resource_id"]: r["capacity_mw"] * r["availability"][h] * (1.0 - r["derate"][h]) for r in thermals}
            pmax_bat = {r["resource_id"]: r["capacity_mw"] * r["availability"][h] * (1.0 - r["derate"][h]) for r in batteries}
            reserve_avail = sum(pmax_th[r["resource_id"]] - vals[r["resource_id"]][h] for r in thermals)
            reserve_avail += sum(max(0.0, pmax_bat[r["resource_id"]] - max(vals[r["resource_id"]][h], 0.0)) for r in batteries)
            if reserve_avail < data["reserve"][h] - 0.05:
                checks["reserve"] += 1
        # thermal
        for r in thermals:
            rid = r["resource_id"]
            arr = vals[rid]
            cap = r["capacity_mw"]
            pmin = r["pmin_ratio"] * cap
            ramp = r["ramp_ratio"] * cap
            for h in range(HORIZON_HOURS):
                p = arr[h]
                pmax = cap * r["availability"][h] * (1.0 - r["derate"][h])
                if p > pmax + 0.01 or p < -0.01:
                    checks["thermal_capacity"] += 1
                if p > 0 and p < pmin - 0.02:
                    checks["thermal_min_output"] += 1
                prev = r["initial_output_mw"] if h == 0 else arr[h - 1]
                if abs(p - prev) > ramp + 0.05:
                    checks["ramp"] += 1
            states = [1 if p > 0 else 0 for p in arr]
            checks["min_up_down"] += _min_up_down_violations(
                states, int(r["initial_online"]), abs(int(r["initial_hours"])),
                int(r["min_up_h"]), int(r["min_down_h"]),
            )
            prev_state = int(r["initial_online"])
            for h in range(HORIZON_HOURS):
                p = arr[h]
                st = states[h]
                breakdown["thermal_marginal"] += r["marginal_cost"] * p
                if st:
                    breakdown["thermal_noload"] += r["no_load_cost"]
                if st == 1 and prev_state == 0:
                    breakdown["thermal_startup"] += r["startup_cost"]
                prev_state = st
        # wind and solar
        for r in winds + solars:
            rid = r["resource_id"]
            cap = r["capacity_mw"]
            for h in range(HORIZON_HOURS):
                p = vals[rid][h]
                ub = cap * r["availability"][h]
                if p < -0.01 or p > ub + 0.01:
                    checks["renewable_bounds"] += 1
        # batteries
        for r in batteries:
            rid = r["resource_id"]
            arr = vals[rid]
            eta = r["eta"]
            E = 4.0 * r["capacity_mw"]
            soc_min = r["soc_min_ratio"] * E
            soc_max = r["soc_max_ratio"] * E
            soc = r["initial_soc_mwh"]
            for h in range(HORIZON_HOURS):
                p = arr[h]
                pmax = r["capacity_mw"] * r["availability"][h] * (1.0 - r["derate"][h])
                if p > pmax + 0.01 or p < -pmax - 0.01:
                    checks["battery_power"] += 1
                if p >= 0:
                    soc = soc - p / eta
                else:
                    soc = soc + (-p) * eta
                if soc < soc_min - 0.02 or soc > soc_max + 0.02:
                    checks["battery_soc"] += 1
            if soc < r["initial_soc_mwh"] - 0.02:
                checks["soc_terminal"] += 1
        # ties
        for r in ties:
            rid = r["resource_id"]
            arr = vals[rid]
            cap = r["capacity_mw"]
            ramp = r["ramp_ratio"] * cap
            for h in range(HORIZON_HOURS):
                p = arr[h]
                ub = min(cap, r["tie_limit"][h]) * r["availability"][h]
                if p < -0.01 or p > ub + 0.01:
                    checks["tie_limit"] += 1
                prev = r["initial_output_mw"] if h == 0 else arr[h - 1]
                if abs(p - prev) > ramp + 0.05:
                    checks["ramp"] += 1
                breakdown["tie"] += r["marginal_cost"] * p

    violations_count = int(sum(checks.values()))
    objective = float(sum(breakdown.values()))
    report_path = out / "dispatch_report.json"
    report_obj = None
    objective_matches = False
    if report_path.exists():
        try:
            rep = json.loads(report_path.read_text(encoding="utf-8"))
            if isinstance(rep.get("objective_usd"), (int, float)):
                report_obj = float(rep["objective_usd"])
                tol = abs(report_obj) * 0.005 + 1.0
                objective_matches = abs(objective - report_obj) <= tol
        except Exception:
            report_obj = None
    expected_resources = len(resources)
    coverage_ok = (
        parsed["coverage_violations"] == 0
        and parsed["present"] == expected_resources
        and parsed["rows"] == expected_resources * HORIZON_HOURS
    )
    ok = bool(violations_count == 0 and coverage_ok and objective_matches)
    report = {
        "schema_version": "1.0",
        "ok": ok,
        "violations_count": violations_count,
        "checks": checks,
        "coverage": {
            "resources_expected": expected_resources,
            "resources_present": parsed["present"],
            "hours": HORIZON_HOURS,
        },
        "balance_max_abs_mw": balance_max_abs,
        "objective_usd": objective,
        "objective_breakdown": breakdown,
        "report_objective_usd": report_obj,
        "objective_matches_report": objective_matches,
    }
    (out / "verify_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("verify: ok=%s violations=%d objective=%.2f (report=%s, matches=%s)" % (ok, violations_count, objective, report_obj, objective_matches))
    return report
