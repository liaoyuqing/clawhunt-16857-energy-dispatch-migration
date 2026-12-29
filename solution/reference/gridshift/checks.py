"""Constraint evaluation shared by 'verify' and the reporting path."""
import math

from .config import (BATTERY_ENERGY_HOURS, HORIZON_HOURS, OFF_THRESHOLD_MW, SUBSTATIONS, TOL)


def _example(check, detail):
    lst = check["examples"]
    if len(lst) < 5:
        lst.append(detail)


def evaluate(schedule, inputs):
    checks = {name: {"count": 0, "examples": []} for name in (
        "coverage", "demand_balance", "thermal_capacity", "thermal_min_output", "renewable_bounds",
        "battery_power", "battery_soc", "soc_terminal", "tie_limit", "ramp", "min_up_down", "reserve")}
    coverage = {"resources_expected": 0, "resources_present": 0, "hours": HORIZON_HOURS}
    finite = True
    cost = {"thermal_marginal": 0.0, "thermal_noload": 0.0, "thermal_startup": 0.0, "tie": 0.0}
    balance_max_abs = 0.0

    for sub in SUBSTATIONS:
        info = inputs[sub]
        resources = info["resource_list"]
        based = {r["resource_id"]: r for r in resources}
        for r in resources:
            rid = r["resource_id"]
            coverage["resources_expected"] += 1
            vals = schedule.get(rid)
            if vals is None or len(vals) != HORIZON_HOURS:
                checks["coverage"]["count"] += 1
                _example(checks["coverage"], {"resource_id": rid, "hours": 0 if vals is None else len(vals)})
                continue
            coverage["resources_present"] += 1
            if any(v is None or not math.isfinite(v) for v in vals):
                finite = False
                checks["coverage"]["count"] += 1
                _example(checks["coverage"], {"resource_id": rid, "detail": "non-finite value"})
        if checks["coverage"]["count"]:
            continue

        # demand balance
        for t in range(HORIZON_HOURS):
            total = sum(schedule[r["resource_id"]][t] for r in resources)
            diff = abs(total - info["demand"][t])
            balance_max_abs = max(balance_max_abs, diff)
            if diff > TOL["balance_mw"]:
                checks["demand_balance"]["count"] += 1
                _example(checks["demand_balance"], {"substation": sub, "hour": t,
                                                     "sum_mw": round(total, 4), "demand_mw": round(info["demand"][t], 4)})
        # reserve
        for t in range(HORIZON_HOURS):
            headroom = 0.0
            for r in resources:
                rid = r["resource_id"]
                if r["type"] == "thermal":
                    pmax = r["capacity_mw"] * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    headroom += pmax - schedule[rid][t]
                elif r["type"] == "battery":
                    lim = r["capacity_mw"] * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    headroom += max(0.0, lim - max(0.0, schedule[rid][t]))
            if headroom < info["reserve"][t] - TOL["reserve_mw"]:
                checks["reserve"]["count"] += 1
                _example(checks["reserve"], {"substation": sub, "hour": t,
                                              "headroom_mw": round(headroom, 3), "required_mw": round(info["reserve"][t], 3)})

        for r in resources:
            rid = r["resource_id"]
            vals = schedule[rid]
            rtype = r["type"]
            if rtype == "thermal":
                cap = r["capacity_mw"]
                pmin = cap * r["pmin_ratio"]
                ramp = cap * r["ramp_ratio"]
                mc = r["marginal_cost_usd_per_mwh"]
                nl = r["no_load_cost_usd_per_h"]
                sc = r["startup_cost_usd"]
                min_up = int(r["min_up_h"])
                min_dn = int(r["min_down_h"])
                prev_on = int(r["initial_online"])
                run = abs(int(r["initial_hours"]))
                state = prev_on
                prev_p = r["initial_output_mw"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    pmax_eff = cap * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    if p > pmax_eff + TOL["capacity_mw"]:
                        checks["thermal_capacity"]["count"] += 1
                        _example(checks["thermal_capacity"], {"resource_id": rid, "hour": t,
                                                               "p_mw": p, "pmax_mw": round(pmax_eff, 3)})
                    if p > 0.01 and p < pmin - TOL["min_output_mw"]:
                        checks["thermal_min_output"]["count"] += 1
                        _example(checks["thermal_min_output"], {"resource_id": rid, "hour": t,
                                                                 "p_mw": p, "pmin_mw": round(pmin, 3)})
                    if abs(p - prev_p) > ramp + TOL["ramp_mw"]:
                        checks["ramp"]["count"] += 1
                        _example(checks["ramp"], {"resource_id": rid, "hour": t, "delta_mw": round(p - prev_p, 3),
                                                   "ramp_mw": round(ramp, 3)})
                    prev_p = p
                    on = 1 if p > OFF_THRESHOLD_MW else 0
                    if on != state:
                        if state == 1 and run < min_up:
                            checks["min_up_down"]["count"] += 1
                            _example(checks["min_up_down"], {"resource_id": rid, "hour": t,
                                                              "detail": "stopped after %d online hours < min_up %d" % (run, min_up)})
                        if state == 0 and run < min_dn:
                            checks["min_up_down"]["count"] += 1
                            _example(checks["min_up_down"], {"resource_id": rid, "hour": t,
                                                              "detail": "started after %d offline hours < min_down %d" % (run, min_dn)})
                        state, run = on, 1
                    else:
                        run += 1
                    if on:
                        cost["thermal_marginal"] += mc * p
                        cost["thermal_noload"] += nl
                        if prev_on == 0:
                            cost["thermal_startup"] += sc
                    prev_on = on
            elif rtype in ("wind", "solar"):
                cap = r["capacity_mw"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    pmax_eff = cap * info["avail"][rid][t]
                    if p < -0.001 or p > pmax_eff + TOL["capacity_mw"]:
                        checks["renewable_bounds"]["count"] += 1
                        _example(checks["renewable_bounds"], {"resource_id": rid, "hour": t,
                                                               "p_mw": p, "pmax_mw": round(pmax_eff, 3)})
            elif rtype == "battery":
                cap = r["capacity_mw"]
                eta = r["round_trip_efficiency"]
                energy = BATTERY_ENERGY_HOURS * cap
                soc_min = r["soc_min_ratio"] * energy
                soc_max = r["soc_max_ratio"] * energy
                soc = r["initial_soc_mwh"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    lim = cap * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    if abs(p) > lim + TOL["capacity_mw"]:
                        checks["battery_power"]["count"] += 1
                        _example(checks["battery_power"], {"resource_id": rid, "hour": t,
                                                            "p_mw": p, "limit_mw": round(lim, 3)})
                    if p >= 0:
                        soc -= p / eta
                    else:
                        soc += (-p) * eta
                    if soc < soc_min - TOL["soc_mwh"] or soc > soc_max + TOL["soc_mwh"]:
                        checks["battery_soc"]["count"] += 1
                        _example(checks["battery_soc"], {"resource_id": rid, "hour": t,
                                                          "soc_mwh": round(soc, 3),
                                                          "bounds_mwh": [round(soc_min, 3), round(soc_max, 3)]})
                if soc < r["initial_soc_mwh"] - TOL["soc_mwh"]:
                    checks["soc_terminal"]["count"] += 1
                    _example(checks["soc_terminal"], {"resource_id": rid, "soc_final_mwh": round(soc, 3),
                                                       "soc_initial_mwh": r["initial_soc_mwh"]})
            else:  # tie
                cap = r["capacity_mw"]
                ramp = cap * r["ramp_ratio"]
                mc = r["marginal_cost_usd_per_mwh"]
                prev_p = r["initial_output_mw"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    lim = min(cap, info["limit"][rid][t]) * info["avail"][rid][t]
                    if abs(p) > lim + TOL["tie_mw"]:
                        checks["tie_limit"]["count"] += 1
                        _example(checks["tie_limit"], {"resource_id": rid, "hour": t,
                                                        "p_mw": p, "limit_mw": round(lim, 3)})
                    if abs(p - prev_p) > ramp + TOL["ramp_mw"]:
                        checks["ramp"]["count"] += 1
                        _example(checks["ramp"], {"resource_id": rid, "hour": t, "delta_mw": round(p - prev_p, 3),
                                                   "ramp_mw": round(ramp, 3)})
                    prev_p = p
                    cost["tie"] += mc * p
    total = sum(c["count"] for c in checks.values())
    if not finite:
        total += 1
    return {
        "ok": total == 0,
        "total_violations": total,
        "checks": {k: {"count": v["count"], "examples": v["examples"]} for k, v in checks.items()},
        "coverage": coverage,
        "balance_max_abs_mw": round(balance_max_abs, 6),
        "cost": {k: round(v, 4) for k, v in cost.items()},
        "objective_usd": round(sum(cost.values()), 4),
        "tolerances": TOL,
    }
