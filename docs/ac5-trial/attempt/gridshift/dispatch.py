"""Day-ahead dispatch solver: per-substation-day MILP with carried state."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import timedelta
from pathlib import Path

import pulp

from .canonical import HORIZON_HOURS, HORIZON_START, STEPS_15M
from .inputs import load_inputs

DAY_HOURS = 24
N_DAYS = HORIZON_HOURS // DAY_HOURS
DEFAULT_TIME_LIMIT = 2.5
DEFAULT_GAP_REL = 0.002
BATTERY_EPS = 1e-6


def _initial_state(data):
    thermal = {}
    battery = {}
    tie = {}
    for r in data["resources"]:
        rid = r["resource_id"]
        if r["type"] == "thermal":
            u = int(r["initial_online"])
            count = abs(int(r["initial_hours"]))
            thermal[rid] = {
                "p": float(r["initial_output_mw"]),
                "u": u,
                "count": count,
            }
        elif r["type"] == "battery":
            battery[rid] = {"soc": float(r["initial_soc_mwh"])}
        elif r["type"] == "tie":
            tie[rid] = {"p": float(r["initial_output_mw"])}
    return {"thermal": thermal, "battery": battery, "tie": tie}


def _day_lp(data, day, state, last_day, time_limit, gap_rel, msg=False, extra_direction=None):
    """Build and solve one 24h MILP. Returns (prob, vars, context) or status info."""
    h0 = day * DAY_HOURS
    T = DAY_HOURS
    prob = pulp.LpProblem("gridshift_%s_d%02d" % (data["substation"], day), pulp.LpMinimize)
    resources = data["resources"]
    thermals = [r for r in resources if r["type"] == "thermal"]
    winds = [r for r in resources if r["type"] == "wind"]
    solars = [r for r in resources if r["type"] == "solar"]
    batteries = [r for r in resources if r["type"] == "battery"]
    ties = [r for r in resources if r["type"] == "tie"]
    demand = data["demand"]
    reserve = data["reserve"]

    pth, uth, sth, wth = {}, {}, {}, {}
    pw, ps, pbat_d, pbat_c, socv, ptie = {}, {}, {}, {}, {}, {}

    for r in thermals:
        rid = r["resource_id"]
        cap = r["capacity_mw"]
        pmin = r["pmin_ratio"] * cap
        ramp = r["ramp_ratio"] * cap
        st = state["thermal"][rid]
        init_u = st["u"]
        init_count = st["count"]
        min_up = int(r["min_up_h"])
        min_down = int(r["min_down_h"])
        for t in range(T):
            h = h0 + t
            pmax = cap * r["availability"][h] * (1.0 - r["derate"][h])
            if pmax < 0.0:
                pmax = 0.0
            pth[rid, t] = pulp.LpVariable("p_%s_%d" % (rid, t), lowBound=0.0, upBound=pmax)
            uth[rid, t] = pulp.LpVariable("u_%s_%d" % (rid, t), cat="Binary")
            sth[rid, t] = pulp.LpVariable("su_%s_%d" % (rid, t), lowBound=0.0)
            wth[rid, t] = pulp.LpVariable("sd_%s_%d" % (rid, t), lowBound=0.0)
            prob += pth[rid, t] >= pmin * uth[rid, t]
            prob += pth[rid, t] <= pmax * uth[rid, t]
        for t in range(T):
            if t == 0:
                prev_p = st["p"]
                prev_u = init_u
            else:
                prev_p = pth[rid, t - 1]
                prev_u = uth[rid, t - 1]
            prob += pth[rid, t] - prev_p <= ramp
            prob += prev_p - pth[rid, t] <= ramp
            prob += sth[rid, t] >= uth[rid, t] - prev_u
            prob += sth[rid, t] <= uth[rid, t]
            prob += sth[rid, t] <= 1 - prev_u
            prob += wth[rid, t] >= prev_u - uth[rid, t]
            prob += wth[rid, t] <= 1 - uth[rid, t]
            prob += wth[rid, t] <= prev_u
        # minimum up / down, truncated at the day boundary (the next day carries the state)
        for t in range(T):
            L = min(min_up, T - t)
            prob += pulp.lpSum(uth[rid, tau] for tau in range(t, t + L)) >= L * sth[rid, t]
            Ld = min(min_down, T - t)
            prob += pulp.lpSum(uth[rid, tau] for tau in range(t, t + Ld)) <= Ld * (1 - wth[rid, t])
        if init_u == 1 and init_count < min_up:
            for t in range(min(min_up - init_count, T)):
                prob += uth[rid, t] == 1
        if init_u == 0 and init_count < min_down:
            for t in range(min(min_down - init_count, T)):
                prob += uth[rid, t] == 0

    for r in winds + solars:
        rid = r["resource_id"]
        cap = r["capacity_mw"]
        target = pw if r["type"] == "wind" else ps
        for t in range(T):
            h = h0 + t
            ub = cap * r["availability"][h]
            if ub < 0.0:
                ub = 0.0
            target[rid, t] = pulp.LpVariable("r_%s_%d" % (rid, t), lowBound=0.0, upBound=ub)

    for r in batteries:
        rid = r["resource_id"]
        cap = r["capacity_mw"]
        eta = r["eta"]
        E = 4.0 * cap
        soc_min = r["soc_min_ratio"] * E
        soc_max = r["soc_max_ratio"] * E
        soc_start = state["battery"][rid]["soc"]
        prev_soc = soc_start
        for t in range(T):
            h = h0 + t
            pmax = cap * r["availability"][h] * (1.0 - r["derate"][h])
            if pmax < 0.0:
                pmax = 0.0
            pbat_d[rid, t] = pulp.LpVariable("bd_%s_%d" % (rid, t), lowBound=0.0, upBound=pmax)
            pbat_c[rid, t] = pulp.LpVariable("bc_%s_%d" % (rid, t), lowBound=0.0, upBound=pmax)
            socv[rid, t] = pulp.LpVariable("soc_%s_%d" % (rid, t), lowBound=soc_min, upBound=soc_max)
            prob += socv[rid, t] == prev_soc - pbat_d[rid, t] / eta + pbat_c[rid, t] * eta
            prev_soc = socv[rid, t]
        if last_day:
            prob += socv[rid, T - 1] >= float(r["initial_soc_mwh"])
        if extra_direction:
            for (erid, et) in extra_direction:
                if erid == rid:
                    z = pulp.LpVariable("z_%s_%d" % (rid, et), cat="Binary")
                    pm = cap * r["availability"][h0 + et] * (1.0 - r["derate"][h0 + et])
                    prob += pbat_d[rid, et] <= pm * z
                    prob += pbat_c[rid, et] <= pm * (1 - z)

    for r in ties:
        rid = r["resource_id"]
        cap = r["capacity_mw"]
        ramp = r["ramp_ratio"] * cap
        st = state["tie"][rid]
        for t in range(T):
            h = h0 + t
            ub = min(cap, r["tie_limit"][h]) * r["availability"][h]
            if ub < 0.0:
                ub = 0.0
            ptie[rid, t] = pulp.LpVariable("tie_%s_%d" % (rid, t), lowBound=0.0, upBound=ub)
            prev_p = st["p"] if t == 0 else ptie[rid, t - 1]
            prob += ptie[rid, t] - prev_p <= ramp
            prob += prev_p - ptie[rid, t] <= ramp

    for t in range(T):
        h = h0 + t
        prob += (
            pulp.lpSum(pth[r["resource_id"], t] for r in thermals)
            + pulp.lpSum(pw[r["resource_id"], t] for r in winds)
            + pulp.lpSum(ps[r["resource_id"], t] for r in solars)
            + pulp.lpSum(pbat_d[r["resource_id"], t] - pbat_c[r["resource_id"], t] for r in batteries)
            + pulp.lpSum(ptie[r["resource_id"], t] for r in ties)
            == demand[h]
        )
        thermal_reserve = pulp.lpSum(
            r["capacity_mw"] * r["availability"][h] * (1.0 - r["derate"][h]) - pth[r["resource_id"], t]
            for r in thermals
        )
        battery_reserve = pulp.lpSum(
            r["capacity_mw"] * r["availability"][h] * (1.0 - r["derate"][h]) - pbat_d[r["resource_id"], t]
            for r in batteries
        )
        prob += thermal_reserve + battery_reserve >= reserve[h]

    prob += (
        pulp.lpSum(r["marginal_cost"] * pth[r["resource_id"], t] for r in thermals for t in range(T))
        + pulp.lpSum(r["no_load_cost"] * uth[r["resource_id"], t] for r in thermals for t in range(T))
        + pulp.lpSum(r["startup_cost"] * sth[r["resource_id"], t] for r in thermals for t in range(T))
        + pulp.lpSum(r["marginal_cost"] * ptie[r["resource_id"], t] for r in ties for t in range(T))
        + BATTERY_EPS * pulp.lpSum(pbat_d[r["resource_id"], t] + pbat_c[r["resource_id"], t] for r in batteries for t in range(T))
    )

    solver = pulp.PULP_CBC_CMD(msg=msg, timeLimit=time_limit, gapRel=gap_rel, threads=1)
    prob.solve(solver)
    ctx = {
        "h0": h0, "T": T, "thermals": thermals, "winds": winds, "solars": solars,
        "batteries": batteries, "ties": ties,
        "pth": pth, "uth": uth, "sth": sth, "wth": wth, "pw": pw, "ps": ps,
        "pbat_d": pbat_d, "pbat_c": pbat_c, "socv": socv, "ptie": ptie,
    }
    return prob, ctx


def solve_substation(data, time_limit=DEFAULT_TIME_LIMIT, gap_rel=DEFAULT_GAP_REL, verbose=False):
    state = _initial_state(data)
    schedule = {r["resource_id"]: [0.0] * HORIZON_HOURS for r in data["resources"]}
    daily = []
    breakdown = {"thermal_marginal": 0.0, "thermal_noload": 0.0, "thermal_startup": 0.0, "tie": 0.0}
    status_counts = {}
    optimal_days = 0
    solve_seconds = 0.0
    for day in range(N_DAYS):
        last_day = day == N_DAYS - 1
        t0 = time.perf_counter()
        prob, ctx = _day_lp(data, day, state, last_day, time_limit, gap_rel, msg=False)
        # Guard against rare simultaneous battery charge/discharge picked by the LP.
        for _retry in range(3):
            bad = []
            for r in ctx["batteries"]:
                rid = r["resource_id"]
                for t in range(DAY_HOURS):
                    d = ctx["pbat_d"][rid, t].varValue or 0.0
                    c = ctx["pbat_c"][rid, t].varValue or 0.0
                    if d > 1e-6 and c > 1e-6:
                        bad.append((rid, t))
            if not bad:
                break
            prob, ctx = _day_lp(data, day, state, last_day, time_limit, gap_rel, msg=False, extra_direction=bad)
        solve_seconds += time.perf_counter() - t0
        lp_status = pulp.LpStatus.get(prob.status, str(prob.status))
        status_counts[lp_status] = status_counts.get(lp_status, 0) + 1
        if lp_status == "Optimal":
            optimal_days += 1
        h0 = ctx["h0"]
        T = ctx["T"]
        day_cost = 0.0
        # extract thermal
        for r in ctx["thermals"]:
            rid = r["resource_id"]
            prev_u = state["thermal"][rid]["u"]
            prev_count = state["thermal"][rid]["count"]
            for t in range(T):
                u_val = 1 if (ctx["uth"][rid, t].varValue or 0.0) > 0.5 else 0
                p_val = ctx["pth"][rid, t].varValue or 0.0
                if u_val == 0:
                    p_val = 0.0
                schedule[rid][h0 + t] = p_val
                start = 1 if (u_val == 1 and prev_u == 0) else 0
                day_cost += r["marginal_cost"] * p_val + r["no_load_cost"] * u_val + r["startup_cost"] * start
                breakdown["thermal_marginal"] += r["marginal_cost"] * p_val
                breakdown["thermal_noload"] += r["no_load_cost"] * u_val
                breakdown["thermal_startup"] += r["startup_cost"] * start
                if t == T - 1:
                    state["thermal"][rid]["p"] = p_val
                    state["thermal"][rid]["u"] = u_val
                # update run-length through the day
                if u_val == prev_u:
                    if t == 0:
                        if u_val == 0:
                            prev_count = prev_count + 1
                        else:
                            prev_count = prev_count + 1
                    else:
                        prev_count = prev_count + 1
                else:
                    prev_count = 1
                prev_u = u_val
            state["thermal"][rid]["count"] = prev_count
            state["thermal"][rid]["u"] = prev_u
        # extract wind/solar
        for r in ctx["winds"]:
            rid = r["resource_id"]
            for t in range(T):
                schedule[rid][h0 + t] = max(0.0, ctx["pw"][rid, t].varValue or 0.0)
        for r in ctx["solars"]:
            rid = r["resource_id"]
            for t in range(T):
                schedule[rid][h0 + t] = max(0.0, ctx["ps"][rid, t].varValue or 0.0)
        # extract batteries: simulate SOC exactly with the sign rule
        for r in ctx["batteries"]:
            rid = r["resource_id"]
            eta = r["eta"]
            soc = state["battery"][rid]["soc"]
            for t in range(T):
                d = max(0.0, ctx["pbat_d"][rid, t].varValue or 0.0)
                c = max(0.0, ctx["pbat_c"][rid, t].varValue or 0.0)
                p_val = d - c
                schedule[rid][h0 + t] = p_val
                if p_val >= 0:
                    soc = soc - p_val / eta
                else:
                    soc = soc + (-p_val) * eta
            state["battery"][rid]["soc"] = soc
        # extract ties
        for r in ctx["ties"]:
            rid = r["resource_id"]
            for t in range(T):
                p_val = max(0.0, ctx["ptie"][rid, t].varValue or 0.0)
                schedule[rid][h0 + t] = p_val
                day_cost += r["marginal_cost"] * p_val
                breakdown["tie"] += r["marginal_cost"] * p_val
            state["tie"][rid]["p"] = schedule[rid][h0 + T - 1]
        daily.append(day_cost)
        if verbose and (day % 5 == 0 or lp_status != "Optimal"):
            print("  %s day %02d %s cost %.2f" % (data["substation"], day, lp_status, day_cost), flush=True)
    return {
        "schedule": schedule,
        "daily": daily,
        "breakdown": breakdown,
        "status_counts": status_counts,
        "optimal_days": optimal_days,
        "solve_seconds": solve_seconds,
    }


def _solve_worker(args):
    data, time_limit, gap_rel = args
    return data["substation"], solve_substation(data, time_limit, gap_rel)


def run_solve(legacy_dir, dsn, out_dir, time_limit=DEFAULT_TIME_LIMIT, gap_rel=DEFAULT_GAP_REL, jobs=None, verbose=False):
    t_start = time.perf_counter()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    subs, resources = load_inputs(legacy_dir, dsn)
    t_solve_start = time.perf_counter()
    if jobs is None:
        try:
            import os
            jobs = min(len(subs), os.cpu_count() or 1)
        except Exception:
            jobs = 1
    jobs = max(1, int(jobs))
    if jobs > 1:
        try:
            import multiprocessing as mp
            ctxmp = mp.get_context("spawn")
            with ctxmp.Pool(processes=jobs) as pool:
                results = pool.map(_solve_worker, [(subs[s], time_limit, gap_rel) for s in sorted(subs)])
        except Exception as exc:
            if verbose:
                print("multiprocessing failed (%s); falling back to sequential" % exc, flush=True)
            results = [(s, solve_substation(subs[s], time_limit, gap_rel, verbose)) for s in sorted(subs)]
    else:
        results = [(s, solve_substation(subs[s], time_limit, gap_rel, verbose)) for s in sorted(subs)]
    sub_results = {s: r for s, r in results}
    solve_wall = time.perf_counter() - t_solve_start
    optimal_days = sum(r["optimal_days"] for r in sub_results.values())
    status_counts = {}
    for r in sub_results.values():
        for k, v in r["status_counts"].items():
            status_counts[k] = status_counts.get(k, 0) + v
    breakdown = {"thermal_marginal": 0.0, "thermal_noload": 0.0, "thermal_startup": 0.0, "tie": 0.0}
    daily_objectives = []
    for s in sorted(subs):
        r = sub_results[s]
        for k in breakdown:
            breakdown[k] += r["breakdown"][k]
        daily_objectives.append({"substation": s, "days": r["daily"], "total_usd": sum(r["daily"])})
    objective = sum(breakdown.values())

    hours = [HORIZON_START + timedelta(hours=h) for h in range(HORIZON_HOURS)]
    hour_labels = [h.strftime("%Y-%m-%dT%H:00:00Z") for h in hours]
    schedule_path = out / "schedule.csv"
    with schedule_path.open("w", encoding="utf-8", newline="") as fh:
        fh.write("resource_id,hour_utc,p_mw\n")
        for r in resources:
            rid = r["resource_id"]
            vals = sub_results[r["substation"]]["schedule"][rid]
            for h in range(HORIZON_HOURS):
                v = vals[h]
                if abs(v) < 5e-7:
                    v = 0.0
                fh.write("%s,%s,%.6f\n" % (rid, hour_labels[h], v))
    sha = hashlib.sha256(schedule_path.read_bytes()).hexdigest()
    report = {
        "schema_version": "1.0",
        "status": "optimal" if optimal_days == N_DAYS * len(subs) else "feasible",
        "horizon": {
            "start_utc": "2026-03-20T00:00:00Z",
            "end_utc": "2026-04-19T00:00:00Z",
            "hours": HORIZON_HOURS,
            "steps_15m": STEPS_15M,
        },
        "substations": len(subs),
        "resources": len(resources),
        "schedule_file": "schedule.csv",
        "schedule_rows": len(resources) * HORIZON_HOURS,
        "schedule_value_count": len(resources) * HORIZON_HOURS,
        "schedule_sha256": sha,
        "objective_usd": objective,
        "objective_breakdown": breakdown,
        "solver": {
            "name": "CBC",
            "engine": "PuLP bundled CBC",
            "pulp_version": pulp.__version__,
            "decomposition": "per-substation-day MILP, state carried across days (thermal ramp/commitment/run-length, tie ramp, battery SOC)",
            "day_hours": DAY_HOURS,
            "days_solved": N_DAYS * len(subs),
            "optimal_days": optimal_days,
            "status_counts": status_counts,
            "time_limit_s": time_limit,
            "gap_rel": gap_rel,
            "solve_seconds": solve_wall,
        },
        "daily_objectives": daily_objectives,
        "runtime_seconds": time.perf_counter() - t_start,
    }
    (out / "dispatch_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("solve: objective %.2f USD, %d optimal days, %.1fs solve, %.1fs wall" % (objective, optimal_days, solve_wall, report["runtime_seconds"]))
    return report
