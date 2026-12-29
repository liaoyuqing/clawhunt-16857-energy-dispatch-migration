"""Load static parameters and canonical hourly inputs for solve/verify."""
from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import psycopg

from .canonical import HORIZON_HOURS, HORIZON_START, read_catalog, read_resources, read_substations

INPUT_KINDS = [
    "demand",
    "reserve_requirement",
    "resource_availability",
    "thermal_derate",
    "battery_derate",
    "tie_limit",
]


def load_hourly_means(dsn, kinds=None):
    kinds = kinds or INPUT_KINDS
    hourly = {}
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT c.series_id, date_trunc('hour', o.ts_utc) AS h, avg(o.value) "
                "FROM observations_15m o JOIN series_catalog c ON c.series_id = o.series_id "
                "WHERE c.kind = ANY(%s) "
                "GROUP BY c.series_id, date_trunc('hour', o.ts_utc) "
                "ORDER BY c.series_id, h",
                (list(kinds),),
            )
            for sid, hour, value in cur.fetchall():
                arr = hourly.get(sid)
                if arr is None:
                    arr = [0.0] * HORIZON_HOURS
                    hourly[sid] = arr
                idx = int((hour - HORIZON_START).total_seconds() // 3600)
                if 0 <= idx < HORIZON_HOURS:
                    arr[idx] = float(value)
    return hourly


def _f(row, key):
    v = row.get(key, "")
    return None if v is None or v.strip() == "" else float(v)


def _i(row, key):
    v = row.get(key, "")
    return None if v is None or v.strip() == "" else int(float(v))


def build_substation_data(legacy_dir, dsn, hourly=None):
    legacy_dir = Path(legacy_dir)
    catalog = read_catalog(legacy_dir)
    resources = read_resources(legacy_dir)
    substations = read_substations(legacy_dir)
    if hourly is None:
        hourly = load_hourly_means(dsn)
    cat = {}
    for r in catalog:
        cat[(r["substation"], r["kind"], r["legacy_column"])] = r["series_id"]
    subs = {}
    for sub in sorted(substations):
        demand = hourly[cat[(sub, "demand", "DEMAND_KW")]]
        reserve = hourly[cat[(sub, "reserve_requirement", "RESERVE_MW")]]
        items = []
        for r in sorted([x for x in resources if x["substation"] == sub], key=lambda x: int(x["resource_index"])):
            idx = int(r["resource_index"])
            item = {
                "resource_id": r["resource_id"],
                "substation": sub,
                "resource_index": idx,
                "type": r["type"],
                "capacity_mw": _f(r, "capacity_mw"),
                "availability": hourly[cat[(sub, "resource_availability", "AVAIL_%02d" % idx)]],
            }
            if r["type"] == "thermal":
                item.update({
                    "pmin_ratio": _f(r, "pmin_ratio"),
                    "ramp_ratio": _f(r, "ramp_ratio"),
                    "min_up_h": _i(r, "min_up_h"),
                    "min_down_h": _i(r, "min_down_h"),
                    "marginal_cost": _f(r, "marginal_cost_usd_per_mwh"),
                    "no_load_cost": _f(r, "no_load_cost_usd_per_h"),
                    "startup_cost": _f(r, "startup_cost_usd"),
                    "initial_online": _i(r, "initial_online"),
                    "initial_hours": _i(r, "initial_hours"),
                    "initial_output_mw": _f(r, "initial_output_mw"),
                    "derate": hourly[cat[(sub, "thermal_derate", "TH_DERATE_%02d" % idx)]],
                })
            elif r["type"] == "battery":
                item.update({
                    "eta": _f(r, "round_trip_efficiency"),
                    "soc_min_ratio": _f(r, "soc_min_ratio"),
                    "soc_max_ratio": _f(r, "soc_max_ratio"),
                    "initial_soc_mwh": _f(r, "initial_soc_mwh"),
                    "derate": hourly[cat[(sub, "battery_derate", "BAT_DERATE_%02d" % (idx - 36))]],
                })
            elif r["type"] == "tie":
                item.update({
                    "ramp_ratio": _f(r, "ramp_ratio"),
                    "marginal_cost": _f(r, "marginal_cost_usd_per_mwh"),
                    "initial_output_mw": _f(r, "initial_output_mw"),
                    "tie_limit": hourly[cat[(sub, "tie_limit", "TIE_LIMIT_%02d" % (idx - 44))]],
                })
            items.append(item)
        subs[sub] = {"substation": sub, "demand": demand, "reserve": reserve, "resources": items}
    return subs, resources


def load_inputs(legacy_dir, dsn):
    return build_substation_data(legacy_dir, dsn)
