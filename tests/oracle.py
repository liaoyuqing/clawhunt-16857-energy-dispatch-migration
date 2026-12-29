"""Independent oracle for the GridShift B4 grading suite.

Re-implements the documented migration rules and constraint semantics from the task
instruction so the hidden tests never import the candidate's code.
"""
import csv
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
HORIZON_START = datetime(2026, 3, 20, 0, 0, tzinfo=UTC)
HORIZON_END = datetime(2026, 4, 19, 0, 0, tzinfo=UTC)
HORIZON_HOURS = 720
STEPS_15M = 2880
HISTORY_START = datetime(2026, 3, 13, 0, 0, tzinfo=UTC)
HISTORY_HOURS = 168
BATTERY_ENERGY_HOURS = 4.0
OFF_THRESHOLD_MW = 0.5
ZONES = {("sub-%02d" % i): ("Europe/Paris" if i <= 6 else "America/Santiago") for i in range(1, 13)}
SUBSTATIONS = ["sub-%02d" % i for i in range(1, 13)]

# Reference objective measured from the reference solution in the task container
# (see docs/evidence/ac2-reference.log).  A schedule is accepted when its
# recomputed cost is between 50% and 101.5% of this value.
ORACLE_COST_USD = 69808639.76
ORACLE_BUDGET_FACTOR = 1.015

TOL = {
    "balance_mw": 0.05, "capacity_mw": 0.01, "min_output_mw": 0.02, "ramp_mw": 0.05,
    "reserve_mw": 0.05, "soc_mwh": 0.02, "tie_mw": 0.01,
}


def _parse_local(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M")


def _parse_utc(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def _fill(values):
    n = len(values)
    out = list(values)
    good = [i for i, v in enumerate(values) if v is not None]
    if not good:
        return [0.0] * n, n
    missing = 0
    for i in range(n):
        if out[i] is not None:
            continue
        missing += 1
        before = [j for j in good if j < i]
        after = [j for j in good if j > i]
        if before and after:
            a, b = before[-1], after[0]
            va, vb = values[a], values[b]
            out[i] = va + (vb - va) * (i - a) / float(b - a)
        elif before:
            out[i] = values[before[-1]]
        else:
            out[i] = values[after[0]]
    return out, missing


def load_catalog(legacy_dir):
    rows = []
    with (Path(legacy_dir) / "series_catalog.csv").open("r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            r["scale"] = float(r["scale"])
            rows.append(r)
    return rows


def load_params(legacy_dir):
    pdir = Path(legacy_dir) / "params"
    with (pdir / "substations.csv").open("r", encoding="utf-8", newline="") as fh:
        subs = {r["substation"]: r for r in csv.DictReader(fh)}
    resources = []
    with (pdir / "resources.csv").open("r", encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            item = {"resource_id": r["resource_id"], "substation": r["substation"],
                    "resource_index": int(r["resource_index"]), "type": r["type"]}
            for key in ("capacity_mw", "pmin_ratio", "ramp_ratio", "min_up_h", "min_down_h",
                        "marginal_cost_usd_per_mwh", "no_load_cost_usd_per_h", "startup_cost_usd",
                        "round_trip_efficiency", "soc_min_ratio", "soc_max_ratio",
                        "initial_soc_mwh", "initial_online", "initial_hours", "initial_output_mw"):
                v = r.get(key, "")
                item[key] = float(v) if v not in ("", None) else None
            resources.append(item)
    return subs, resources


def dst_days():
    out = []
    for zone_name in sorted(set(ZONES.values())):
        zone = ZoneInfo(zone_name)
        day = HORIZON_START.astimezone(zone).date() - timedelta(days=1)
        last = HORIZON_END.astimezone(zone).date() + timedelta(days=1)
        while day <= last:
            nxt = day + timedelta(days=1)
            a = datetime(day.year, day.month, day.day, tzinfo=zone).astimezone(UTC)
            b = datetime(nxt.year, nxt.month, nxt.day, tzinfo=zone).astimezone(UTC)
            hours = int((b - a).total_seconds() // 3600)
            if hours != 24 and a >= HORIZON_START and b <= HORIZON_END:
                out.append({"timezone": zone_name, "local_date": day.isoformat(), "hours": hours})
            day = nxt
    return out


def expected_dataset(legacy_dir):
    legacy_dir = Path(legacy_dir)
    catalog = load_catalog(legacy_dir)
    counts = {"legacy_files_read": 0, "legacy_rows_read": 0, "phantom_rows_dropped": 0,
              "phantom_cells_dropped": 0, "repeated_rows_reconstructed": 0,
              "repeated_cells_reconstructed": 0, "padding_rows_dropped": 0,
              "missing_cells_filled_horizon": 0, "missing_cells_filled_history": 0}
    hourly = {}
    history = {}
    by_sub = {}
    sys_rows = []
    for r in catalog:
        (sys_rows if r["source"] == "system" else by_sub.setdefault(r["substation"], [])).append(r)

    def read_sub(sub, which):
        zone = ZoneInfo(ZONES[sub])
        cols = [r["legacy_column"] for r in by_sub[sub]]
        if which == "horizon":
            files = sorted((legacy_dir / sub).glob("*.csv"))
            win_start, win_hours = HORIZON_START, HORIZON_HOURS
        else:
            files = [legacy_dir / "history" / (sub + ".csv")]
            win_start, win_hours = HISTORY_START, HISTORY_HOURS
        win_end = win_start + timedelta(hours=win_hours)
        store = {}
        for path in files:
            counts["legacy_files_read"] += 1
            with path.open("r", encoding="utf-8", newline="") as fh:
                for row in csv.DictReader(fh):
                    counts["legacy_rows_read"] += 1
                    local = _parse_local(row["local_time"])
                    utc0 = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
                    if which == "horizon" and utc0.astimezone(zone).replace(tzinfo=None) != local:
                        counts["phantom_rows_dropped"] += 1
                        counts["phantom_cells_dropped"] += len(cols)
                        continue
                    vals = {c: (float(row[c]) if row.get(c, "").strip() != "" else None) for c in cols}
                    if win_start <= utc0 < win_end:
                        store[utc0] = vals
                    elif which == "horizon":
                        counts["padding_rows_dropped"] += 1
                    if which == "horizon":
                        utc1 = local.replace(tzinfo=zone, fold=1).astimezone(UTC)
                        if utc1 != utc0 and utc1.astimezone(zone).replace(tzinfo=None) == local:
                            if win_start <= utc1 < win_end:
                                store[utc1] = dict(vals)
                                counts["repeated_rows_reconstructed"] += 1
                                counts["repeated_cells_reconstructed"] += len(cols)
        hours = [win_start + timedelta(hours=h) for h in range(win_hours)]
        result = {}
        for r in by_sub[sub]:
            c = r["legacy_column"]
            raw = [store.get(h, {}).get(c) for h in hours]
            filled, missing = _fill(raw)
            if which == "horizon":
                counts["missing_cells_filled_horizon"] += missing
            else:
                counts["missing_cells_filled_history"] += missing
            result[r["series_id"]] = [v * r["scale"] for v in filled]
        return result

    for sub in sorted(by_sub):
        hourly.update(read_sub(sub, "horizon"))
        history.update(read_sub(sub, "history"))

    def read_system(filename, start, n):
        store = {}
        counts["legacy_files_read"] += 1
        with (legacy_dir / filename).open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                counts["legacy_rows_read"] += 1
                utc = _parse_utc(row["utc_time"])
                store[utc] = {r["legacy_column"]: (float(row[r["legacy_column"]])
                                                   if row.get(r["legacy_column"], "").strip() != "" else None)
                              for r in sys_rows}
        hours = [start + timedelta(hours=h) for h in range(n)]
        result = {}
        for r in sys_rows:
            c = r["legacy_column"]
            raw = [store.get(h, {}).get(c) for h in hours]
            filled, missing = _fill(raw)
            key = "missing_cells_filled_horizon" if filename == "system.csv" else "missing_cells_filled_history"
            counts[key] += missing
            result[r["series_id"]] = [v * r["scale"] for v in filled]
        return result

    hourly.update(read_system("system.csv", HORIZON_START, HORIZON_HOURS))
    history.update(read_system("history/system.csv", HISTORY_START, HISTORY_HOURS))
    counts.update({"series_total": len(catalog), "horizon_hours": HORIZON_HOURS,
                   "horizon_steps_15m": STEPS_15M,
                   "observations_written": len(catalog) * STEPS_15M,
                   "history_rows_written": len(catalog) * HISTORY_HOURS,
                   "dst_days": dst_days(), "kinds": {}})
    for r in catalog:
        counts["kinds"][r["kind"]] = counts["kinds"].get(r["kind"], 0) + 1
    return {"catalog": catalog, "hourly": hourly, "history": history, "counts": counts,
            "col_to_sid": {(r["substation"], r["legacy_column"]): r["series_id"] for r in catalog}}


def hourly_inputs(dataset, legacy_dir):
    subs, resources = load_params(legacy_dir)
    col_to_sid = dataset["col_to_sid"]
    hourly = dataset["hourly"]
    inputs = {}
    for sub in SUBSTATIONS:
        res = sorted([r for r in resources if r["substation"] == sub], key=lambda x: x["resource_index"])
        info = {"resource_list": res, "demand": hourly[col_to_sid[(sub, "DEMAND_KW")]],
                "reserve": hourly[col_to_sid[(sub, "RESERVE_MW")]], "avail": {}, "derate": {}, "limit": {}}
        for r in res:
            rid = r["resource_id"]
            idx = r["resource_index"]
            info["avail"][rid] = hourly[col_to_sid[(sub, "AVAIL_%02d" % idx)]]
            if r["type"] == "thermal":
                info["derate"][rid] = hourly[col_to_sid[(sub, "TH_DERATE_%02d" % idx)]]
            elif r["type"] == "battery":
                info["derate"][rid] = hourly[col_to_sid[(sub, "BAT_DERATE_%02d" % (idx - 36))]]
            else:
                info["derate"][rid] = [0.0] * HORIZON_HOURS
            if r["type"] == "tie":
                info["limit"][rid] = hourly[col_to_sid[(sub, "TIE_LIMIT_%02d" % (idx - 44))]]
            else:
                info["limit"][rid] = [1e12] * HORIZON_HOURS
        inputs[sub] = info
    return inputs, resources


def load_schedule(path):
    schedule = {}
    order_ok = True
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rid = row["resource_id"]
            try:
                v = float(row["p_mw"])
            except (TypeError, ValueError):
                v = float("nan")
            schedule.setdefault(rid, []).append(v)
    return schedule


def check_schedule(schedule, inputs):
    checks = ["coverage", "demand_balance", "thermal_capacity", "thermal_min_output",
              "renewable_bounds", "battery_power", "battery_soc", "soc_terminal", "tie_limit",
              "ramp", "min_up_down", "reserve"]
    violations = {k: 0 for k in checks}
    examples = {}
    cost = 0.0
    balance_max = 0.0

    def bad(name, detail):
        violations[name] += 1
        if name not in examples:
            examples[name] = detail

    for sub, info in inputs.items():
        resources = info["resource_list"]
        for r in resources:
            rid = r["resource_id"]
            if rid not in schedule or len(schedule[rid]) != HORIZON_HOURS:
                bad("coverage", {"resource_id": rid, "hours": len(schedule.get(rid, []))})
                continue
            if any(v is None or not math.isfinite(v) for v in schedule[rid]):
                bad("coverage", {"resource_id": rid, "detail": "non-finite"})
        if any(violations[k] for k in ("coverage",)):
            continue
        for t in range(HORIZON_HOURS):
            total = sum(schedule[r["resource_id"]][t] for r in resources)
            diff = abs(total - info["demand"][t])
            balance_max = max(balance_max, diff)
            if diff > TOL["balance_mw"]:
                bad("demand_balance", {"substation": sub, "hour": t, "error_mw": round(diff, 4)})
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
                bad("reserve", {"substation": sub, "hour": t, "headroom_mw": round(headroom, 3)})

        for r in resources:
            rid = r["resource_id"]
            vals = schedule[rid]
            kind = r["type"]
            cap = r["capacity_mw"]
            if kind == "thermal":
                pmin = cap * r["pmin_ratio"]
                ramp = cap * r["ramp_ratio"]
                mc = r["marginal_cost_usd_per_mwh"]
                nl = r["no_load_cost_usd_per_h"]
                sc = r["startup_cost_usd"]
                min_up = int(r["min_up_h"])
                min_dn = int(r["min_down_h"])
                prev_p = r["initial_output_mw"]
                prev_on = int(r["initial_online"])
                state = prev_on
                run = abs(int(r["initial_hours"]))
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    pmax_eff = cap * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    if p > pmax_eff + TOL["capacity_mw"]:
                        bad("thermal_capacity", {"resource_id": rid, "hour": t, "p_mw": p})
                    if p > 0.01 and p < pmin - TOL["min_output_mw"]:
                        bad("thermal_min_output", {"resource_id": rid, "hour": t, "p_mw": p})
                    if abs(p - prev_p) > ramp + TOL["ramp_mw"]:
                        bad("ramp", {"resource_id": rid, "hour": t})
                    prev_p = p
                    on = 1 if p > OFF_THRESHOLD_MW else 0
                    if on != state:
                        if state == 1 and run < min_up:
                            bad("min_up_down", {"resource_id": rid, "hour": t, "detail": "min_up"})
                        if state == 0 and run < min_dn:
                            bad("min_up_down", {"resource_id": rid, "hour": t, "detail": "min_down"})
                        state, run = on, 1
                    else:
                        run += 1
                    if on:
                        cost += mc * p + nl
                        if prev_on == 0:
                            cost += sc
                    prev_on = on
            elif kind in ("wind", "solar"):
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    if p < -0.001 or p > cap * info["avail"][rid][t] + TOL["capacity_mw"]:
                        bad("renewable_bounds", {"resource_id": rid, "hour": t, "p_mw": p})
            elif kind == "battery":
                eta = r["round_trip_efficiency"]
                energy = BATTERY_ENERGY_HOURS * cap
                soc_min = r["soc_min_ratio"] * energy
                soc_max = r["soc_max_ratio"] * energy
                soc = r["initial_soc_mwh"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    lim = cap * info["avail"][rid][t] * (1.0 - info["derate"][rid][t])
                    if abs(p) > lim + TOL["capacity_mw"]:
                        bad("battery_power", {"resource_id": rid, "hour": t, "p_mw": p})
                    if p >= 0:
                        soc -= p / eta
                    else:
                        soc += (-p) * eta
                    if soc < soc_min - TOL["soc_mwh"] or soc > soc_max + TOL["soc_mwh"]:
                        bad("battery_soc", {"resource_id": rid, "hour": t, "soc_mwh": round(soc, 3)})
                if soc < r["initial_soc_mwh"] - TOL["soc_mwh"]:
                    bad("soc_terminal", {"resource_id": rid, "soc_final_mwh": round(soc, 3)})
            else:  # tie
                ramp = cap * r["ramp_ratio"]
                mc = r["marginal_cost_usd_per_mwh"]
                prev_p = r["initial_output_mw"]
                for t in range(HORIZON_HOURS):
                    p = vals[t]
                    lim = min(cap, info["limit"][rid][t]) * info["avail"][rid][t]
                    if abs(p) > lim + TOL["tie_mw"]:
                        bad("tie_limit", {"resource_id": rid, "hour": t, "p_mw": p})
                    if abs(p - prev_p) > ramp + TOL["ramp_mw"]:
                        bad("ramp", {"resource_id": rid, "hour": t})
                    prev_p = p
                    cost += mc * p
    return {"violations": violations, "violations_total": sum(violations.values()),
            "examples": examples, "objective_usd": round(cost, 4), "balance_max_abs_mw": round(balance_max, 6)}
