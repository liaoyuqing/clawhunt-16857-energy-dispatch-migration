#!/usr/bin/env python3
"""Deterministic synthetic dataset generator for GridShift B4 (energy dispatch migration).

Writes the *legacy* hourly export tree consumed by the task environment:
  <out>/sub-XX/<YYYY-MM-DD>.csv   local naive hours, 24 labelled rows per local day
  <out>/system.csv                system series on naive UTC hours
  <out>/history/sub-XX.csv        7 UTC days of history exported on local days
  <out>/history/system.csv        7 days of system history (naive UTC)
  <out>/params/*.csv              static resource and substation parameters
  <out>/series_catalog.csv        1000 canonical series with kind/unit/scale
  <out>/README.md                 legacy export notes
  <out>/legacy_manifest.json      counts + sha256 per file (deterministic)

Everything is synthetic: no real grid, customer or market data is used.
Run:  python gen_legacy.py --out /app/legacy
"""
import argparse
import csv
import hashlib
import json
import math
import random
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
HORIZON_START = datetime(2026, 3, 20, tzinfo=UTC)
HORIZON_END = datetime(2026, 4, 19, tzinfo=UTC)          # 720 h, 2880 quarter-hours
HISTORY_START = datetime(2026, 3, 13, tzinfo=UTC)        # 168 h of history
HISTORY_END = HORIZON_START
LOCAL_PAD_START = date(2026, 3, 18)                      # padding local day before window
LOCAL_PAD_END = date(2026, 4, 20)                        # padding local day after window

ZONE_BY_SUB = {}
for _i in range(1, 13):
    ZONE_BY_SUB["sub-%02d" % _i] = "Europe/Paris" if _i <= 6 else "America/Santiago"

KINDS = ["thermal", "wind", "solar", "battery", "tie"]
RESOURCE_LAYOUT = []
for _i in range(1, 13):
    RESOURCE_LAYOUT.append((_i, "thermal", _i))
for _j in range(1, 17):
    RESOURCE_LAYOUT.append((12 + _j, "wind", _j))
for _k in range(1, 9):
    RESOURCE_LAYOUT.append((28 + _k, "solar", _k))
for _m in range(1, 9):
    RESOURCE_LAYOUT.append((36 + _m, "battery", _m))
for _n in range(1, 5):
    RESOURCE_LAYOUT.append((44 + _n, "tie", _n))

SUB_COLUMNS = ["AVAIL_%02d" % i for i in range(1, 49)]
SUB_COLUMNS += ["TH_DERATE_%02d" % i for i in range(1, 13)]
SUB_COLUMNS += ["BAT_DERATE_%02d" % i for i in range(1, 9)]
SUB_COLUMNS += ["TIE_LIMIT_%02d" % i for i in range(1, 5)]
SUB_COLUMNS += ["DEMAND_KW", "RESERVE_MW", "TEMP_C", "WIND_MS", "IRR_WM2"]
SUB_COLUMNS += ["WIND_SCEN_%02d" % i for i in range(1, 4)]
SUB_COLUMNS += ["SOLAR_SCEN_%02d" % i for i in range(1, 4)]
SYS_COLUMNS = ["PRICE_CENTS", "RESERVE_PRICE", "LOSS_FACTOR", "CARBON_INTENSITY"]

DECIMALS = {}
for _c in SUB_COLUMNS:
    if _c.startswith("AVAIL_") or _c.startswith("TH_DERATE_") or _c.startswith("BAT_DERATE_") or _c.startswith("WIND_SCEN_") or _c.startswith("SOLAR_SCEN_"):
        DECIMALS[_c] = 3
    elif _c == "DEMAND_KW":
        DECIMALS[_c] = 1
    elif _c in ("TIE_LIMIT_%02d" % i for i in range(1, 5)) or _c == "RESERVE_MW":
        DECIMALS[_c] = 2
    elif _c in ("TEMP_C", "WIND_MS"):
        DECIMALS[_c] = 2
    elif _c == "IRR_WM2":
        DECIMALS[_c] = 1
    else:
        DECIMALS[_c] = 3
for _c in SYS_COLUMNS:
    DECIMALS[_c] = 2 if _c in ("PRICE_CENTS", "RESERVE_PRICE", "CARBON_INTENSITY") else 3


def h01(*parts):
    raw = "|".join(str(p) for p in parts).encode("utf-8")
    return int.from_bytes(hashlib.blake2b(raw, digest_size=8).digest(), "big") / float(2 ** 64)


def catalog_rows():
    rows = []
    sid = 0
    for sub_i in range(1, 13):
        sub = "sub-%02d" % sub_i
        for col in SUB_COLUMNS:
            sid += 1
            if col.startswith("AVAIL_"):
                kind, unit, scale = "resource_availability", "ratio", 1.0
            elif col.startswith("TH_DERATE_"):
                kind, unit, scale = "thermal_derate", "ratio", 1.0
            elif col.startswith("BAT_DERATE_"):
                kind, unit, scale = "battery_derate", "ratio", 1.0
            elif col.startswith("TIE_LIMIT_"):
                kind, unit, scale = "tie_limit", "MW", 1.0
            elif col == "DEMAND_KW":
                kind, unit, scale = "demand", "MW", 0.001
            elif col == "RESERVE_MW":
                kind, unit, scale = "reserve_requirement", "MW", 1.0
            elif col == "TEMP_C":
                kind, unit, scale = "temperature", "degC", 1.0
            elif col == "WIND_MS":
                kind, unit, scale = "wind_speed", "m/s", 1.0
            elif col == "IRR_WM2":
                kind, unit, scale = "irradiance", "W/m2", 1.0
            elif col.startswith("WIND_SCEN_"):
                kind, unit, scale = "wind_scenario", "ratio", 1.0
            elif col.startswith("SOLAR_SCEN_"):
                kind, unit, scale = "solar_scenario", "ratio", 1.0
            else:
                raise AssertionError(col)
            rows.append({"series_id": "s%04d" % sid, "kind": kind, "substation": sub,
                         "source": "substation", "legacy_column": col, "unit": unit, "scale": scale})
    for col in SYS_COLUMNS:
        sid += 1
        if col == "PRICE_CENTS":
            kind, unit, scale = "system_price", "USD/MWh", 0.01
        elif col == "RESERVE_PRICE":
            kind, unit, scale = "system_reserve_price", "USD/MWh", 1.0
        elif col == "LOSS_FACTOR":
            kind, unit, scale = "system_loss_factor", "ratio", 1.0
        else:
            kind, unit, scale = "system_carbon", "tCO2/MWh", 1.0
        rows.append({"series_id": "s%04d" % sid, "kind": kind, "substation": "SYSTEM",
                     "source": "system", "legacy_column": col, "unit": unit, "scale": scale})
    return rows


def resource_params():
    """Deterministic static parameters for the 576 resources."""
    rows = []
    for sub_i in range(1, 13):
        sub = "sub-%02d" % sub_i
        for idx, rtype, local_i in RESOURCE_LAYOUT:
            rng = random.Random(100000 * sub_i + idx)
            row = {"resource_id": "%s.res-%02d" % (sub, idx), "substation": sub,
                   "resource_index": idx, "type": rtype,
                   "capacity_mw": "", "pmin_ratio": "", "ramp_ratio": "",
                   "min_up_h": "", "min_down_h": "", "marginal_cost_usd_per_mwh": "",
                   "no_load_cost_usd_per_h": "", "startup_cost_usd": "",
                   "round_trip_efficiency": "", "soc_min_ratio": "", "soc_max_ratio": "",
                   "initial_soc_mwh": "", "initial_online": "", "initial_hours": "",
                   "initial_output_mw": ""}
            if rtype == "thermal":
                cap = round(rng.uniform(70.0, 100.0), 1)
                pmin_ratio = round(rng.uniform(0.08, 0.12), 3)
                ramp_ratio = round(rng.uniform(0.40, 0.60), 3)
                min_up = rng.randint(2, 4)
                min_dn = rng.randint(2, 4)
                row.update({
                    "capacity_mw": cap, "pmin_ratio": pmin_ratio, "ramp_ratio": ramp_ratio,
                    "min_up_h": min_up, "min_down_h": min_dn,
                    "marginal_cost_usd_per_mwh": round(rng.uniform(30.0, 62.0), 2),
                    "no_load_cost_usd_per_h": round(rng.uniform(60.0, 180.0), 2),
                    "startup_cost_usd": round(rng.uniform(220.0, 620.0), 2),
                })
                online = 1 if rng.random() < 0.55 else 0
                if online:
                    hours = rng.randint(1, min_up + 2)
                    init_out = round(cap * pmin_ratio + rng.random() * 0.35 * cap, 2)
                else:
                    hours = -rng.randint(1, min_dn + 2)
                    init_out = 0.0
                row.update({"initial_online": online, "initial_hours": hours,
                            "initial_output_mw": init_out})
            elif rtype in ("wind", "solar"):
                cap = round(rng.uniform(18.0, 32.0) if rtype == "wind" else rng.uniform(14.0, 26.0), 1)
                row.update({"capacity_mw": cap})
            elif rtype == "battery":
                cap = round(rng.uniform(16.0, 32.0), 1)
                eff = round(rng.uniform(0.86, 0.92), 3)
                init_ratio = round(rng.uniform(0.35, 0.65), 3)
                row.update({"capacity_mw": cap, "round_trip_efficiency": eff,
                            "soc_min_ratio": 0.10, "soc_max_ratio": 0.95,
                            "initial_soc_mwh": round(init_ratio * 4.0 * cap, 2)})
            else:  # tie
                cap = round(rng.uniform(120.0, 160.0), 1)
                row.update({"capacity_mw": cap, "ramp_ratio": round(rng.uniform(0.35, 0.55), 3),
                            "marginal_cost_usd_per_mwh": round(rng.uniform(35.0, 95.0), 2),
                            "initial_output_mw": round(rng.uniform(0.0, 0.3) * cap, 2)})
            rows.append(row)
    return rows


class Truth:
    """Deterministic smooth synthetic value functions."""

    def __init__(self):
        self.peak = {}
        for sub_i in range(1, 13):
            self.peak["sub-%02d" % sub_i] = 320.0 + 14.0 * (sub_i % 5) + 24.0 * h01("peak", sub_i)

    def values(self, sub_i, utc_dt):
        sub = "sub-%02d" % sub_i
        tz = ZoneInfo(ZONE_BY_SUB[sub])
        loc = utc_dt.astimezone(tz)
        lh = loc.hour + loc.minute / 60.0
        t = (utc_dt - datetime(2026, 3, 1, tzinfo=UTC)).total_seconds() / 3600.0
        hi = int(round(t))
        out = {}
        # resource availability
        for idx, rtype, li in RESOURCE_LAYOUT:
            col = "AVAIL_%02d" % idx
            if rtype == "thermal":
                out[col] = round(0.93 + 0.065 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 61.0 + h01("tavail", sub_i, li) * 6.28)), 3)
            elif rtype == "wind":
                ph = h01("wphase", sub_i, li) * 6.28
                cf = 0.36 + 0.24 * math.sin(2 * math.pi * (t / 24.0 + ph / 6.28)) + 0.14 * math.sin(2 * math.pi * t / 71.0 + ph) + 0.10 * (h01("wn", sub_i, li, hi) - 0.5)
                out[col] = min(0.95, max(0.03, cf))
            elif rtype == "solar":
                cloud = 0.62 + 0.28 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 37.0 + h01("scloud", sub_i, li) * 6.28))
                day = max(0.0, math.sin(math.pi * (lh - 6.0) / 12.0))
                out[col] = min(0.92, max(0.0, day * cloud * (0.92 + 0.16 * (h01("sn", sub_i, li, hi) - 0.5))))
            elif rtype == "battery":
                out[col] = 0.0 if h01("bout", sub_i, li, hi) < 0.004 else 1.0
            else:  # tie
                out[col] = round(0.95 + 0.045 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 67.0 + h01("tavail", sub_i, li) * 6.28)), 3)
        # thermal derates
        for i in range(1, 13):
            out["TH_DERATE_%02d" % i] = round(0.06 + 0.05 * math.sin(2 * math.pi * t / 43.0 + h01("thd", sub_i, i) * 6.28) + 0.01 * h01("thdn", sub_i, i, hi), 4)
        # battery derates
        for i in range(1, 9):
            out["BAT_DERATE_%02d" % i] = round(0.035 + 0.035 * math.sin(2 * math.pi * t / 55.0 + h01("btd", sub_i, i) * 6.28), 4)
        # tie limits
        for i in range(1, 5):
            base = 92.0 + 26.0 * math.sin(2 * math.pi * t / 168.0 + h01("tlim", sub_i, i) * 6.28) + 8.0 * (h01("tlimn", sub_i, i, hi) - 0.5)
            out["TIE_LIMIT_%02d" % i] = round(min(118.0, max(55.0, base)), 2)
        # demand (kW)
        shape = 0.92 + 0.18 * math.sin(2 * math.pi * (lh - 9.0) / 24.0) + 0.08 * math.sin(2 * math.pi * (lh - 18.0) / 12.0)
        demand = self.peak[sub] * shape * (1.0 + 0.05 * (h01("dn", sub_i, hi) - 0.5))
        out["DEMAND_KW"] = round(demand * 1000.0, 1)
        out["RESERVE_MW"] = round(0.15 * demand * (0.92 + 0.16 * h01("rn", sub_i, hi)), 2)
        out["TEMP_C"] = round(9.0 + 6.0 * (sub_i > 6) + 7.0 * math.sin(2 * math.pi * (lh - 9.0) / 24.0) + 3.0 * (h01("tn", sub_i, hi) - 0.5), 2)
        out["WIND_MS"] = round(4.0 + 3.5 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 31.0 + h01("wm", sub_i) * 6.28)) + 1.0 * (h01("wn2", sub_i, hi) - 0.5), 2)
        out["IRR_WM2"] = round(max(0.0, 880.0 * max(0.0, math.sin(math.pi * (lh - 6.0) / 12.0)) * (0.7 + 0.25 * h01("irn", sub_i, hi))), 1)
        for i in range(1, 4):
            out["WIND_SCEN_%02d" % i] = round(0.88 + 0.16 * (0.5 + 0.5 * math.sin(2 * math.pi * t / (29.0 + 6 * i) + h01("ws", sub_i, i) * 6.28)), 3)
            out["SOLAR_SCEN_%02d" % i] = round(0.86 + 0.18 * (0.5 + 0.5 * math.sin(2 * math.pi * t / (33.0 + 5 * i) + h01("ss", sub_i, i) * 6.28)), 3)
        return out

    def system_values(self, utc_dt):
        t = (utc_dt - datetime(2026, 3, 1, tzinfo=UTC)).total_seconds() / 3600.0
        hi = int(round(t))
        price = 46.0 + 22.0 * math.sin(2 * math.pi * (t % 24) / 24.0 - 1.9) + 10.0 * math.sin(2 * math.pi * t / 168.0) + 9.0 * (h01("px", hi) - 0.5)
        return {
            "PRICE_CENTS": round(min(140.0, max(18.0, price)) * 100.0, 2),
            "RESERVE_PRICE": round(6.0 + 4.0 * (0.5 + 0.5 * math.sin(2 * math.pi * t / 48.0)) + 1.0 * h01("rp", hi), 2),
            "LOSS_FACTOR": round(1.032 + 0.012 * math.sin(2 * math.pi * t / 96.0), 3),
            "CARBON_INTENSITY": round(0.28 + 0.10 * math.sin(2 * math.pi * t / 72.0) + 0.02 * h01("ci", hi), 3),
        }


def fmt(col, value):
    return ("%." + str(DECIMALS[col]) + "f") % value


def local_day_rows(truth, sub_i, day, first_row_index):
    """Return list of dicts for one local day file (24 labelled rows)."""
    sub = "sub-%02d" % sub_i
    tz = ZoneInfo(ZONE_BY_SUB[sub])
    rows = []
    last_values = None
    for h in range(24):
        naive = datetime(day.year, day.month, day.day, h, 0, 0)
        utc_dt = naive.replace(tzinfo=tz, fold=0).astimezone(UTC)
        back = utc_dt.astimezone(tz).replace(tzinfo=None)
        phantom = (back != naive)
        if phantom:
            values = dict(last_values)  # phantom hour copies the previous real hour
        else:
            values = truth.values(sub_i, utc_dt)
            last_values = values
        rows.append({"local_time": naive.strftime("%Y-%m-%d %H:%M"), "utc": None if phantom else utc_dt,
                     "phantom": phantom, "values": {c: fmt(c, values[c]) for c in SUB_COLUMNS}})
    return rows


def protect_rows(rows, sub_i):
    protected = set()
    for i, r in enumerate(rows):
        if r["phantom"]:
            for k in range(max(0, i - 3), min(len(rows), i + 4)):
                protected.add(k)
        # repeated local hour row (mark via flag set by caller)
        if r.get("repeated_start"):
            for k in range(max(0, i - 3), min(len(rows), i + 4)):
                protected.add(k)
    for k in range(4):
        protected.add(k)
        protected.add(len(rows) - 1 - k)
    return protected


def blank_rows(rng, rows, protected, cols, p):
    blanked = 0
    for ci, col in enumerate(cols):
        run = 0
        for i, row in enumerate(rows):
            if i in protected or row.get("phantom"):
                run = 0
                continue
            if run < 2 and rng.random() < p:
                row["values"][col] = ""
                run += 1
                blanked += 1
            else:
                run = 0
    return blanked


def write_csv(path, header, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, "") for h in header])


def generate(out_dir, seed=20260320):
    out = Path(out_dir)
    if out.exists():
        # only remove the generated subtrees, keep anything else untouched
        for name in ["sub-01", "sub-02", "sub-03", "sub-04", "sub-05", "sub-06", "sub-07", "sub-08",
                     "sub-09", "sub-10", "sub-11", "sub-12", "system.csv", "history", "params",
                     "series_catalog.csv", "README.md", "legacy_manifest.json"]:
            p = out / name
            if p.is_dir():
                import shutil
                shutil.rmtree(p)
            elif p.is_file():
                p.unlink()
    out.mkdir(parents=True, exist_ok=True)
    truth = Truth()
    manifest = {"generator": "gen_legacy.py", "seed": seed, "files": {}, "counts": {}}
    total_values = 0
    total_cells = 0
    total_blanks = 0
    total_rows = 0

    # ---- params ----
    params_dir = out / "params"
    sub_rows = []
    for sub_i in range(1, 13):
        sub = "sub-%02d" % sub_i
        sub_rows.append({"substation": sub, "timezone": ZONE_BY_SUB[sub], "resource_count": 48,
                         "peak_demand_mw": round(truth.peak[sub], 2)})
    res_rows = resource_params()
    write_csv(params_dir / "substations.csv", ["substation", "timezone", "resource_count", "peak_demand_mw"], sub_rows)
    res_header = list(res_rows[0].keys())
    write_csv(params_dir / "resources.csv", res_header, res_rows)

    # ---- catalog ----
    cat = catalog_rows()
    write_csv(out / "series_catalog.csv",
              ["series_id", "kind", "substation", "source", "legacy_column", "unit", "scale"], cat)

    # ---- substation hourly exports (padding days) ----
    per_sub_rows = {}
    for sub_i in range(1, 13):
        sub = "sub-%02d" % sub_i
        rng = random.Random(seed + 7919 * sub_i)
        rows = []
        day = LOCAL_PAD_START
        while day <= LOCAL_PAD_END:
            rows.extend(local_day_rows(truth, sub_i, day, len(rows)))
            day += timedelta(days=1)
        # mark the first row of the repeated hour (Santiago 2026-04-04 23:00) as protected
        for r in rows:
            if r["local_time"] == "2026-04-04 23:00" and ZONE_BY_SUB[sub] == "America/Santiago":
                r["repeated_start"] = True
        protected = protect_rows(rows, sub_i)
        blanks = blank_rows(rng, rows, protected, SUB_COLUMNS, 0.011)
        total_blanks += blanks
        # group by local date
        by_day = {}
        for r in rows:
            key = r["local_time"][:10]
            by_day.setdefault(key, []).append(r)
        for date_str, day_rows in by_day.items():
            path = out / sub / (date_str + ".csv")
            write_csv(path, ["local_time"] + SUB_COLUMNS,
                      [{"local_time": r["local_time"], **r["values"]} for r in day_rows])
            total_cells += len(day_rows) * len(SUB_COLUMNS)
        per_sub_rows[sub] = rows
        total_rows += len(rows)
        total_values += len(rows) * len(SUB_COLUMNS)
        # sha256 of concatenated files is expensive; hash per file at the end

    # ---- system hourly export (horizon) ----
    rng = random.Random(seed + 99991)
    sys_start_h = int((HORIZON_START - HISTORY_START).total_seconds() // 3600)
    n_horizon_h = int((HORIZON_END - HORIZON_START).total_seconds() // 3600)
    sys_rows = []
    for k in range(n_horizon_h):
        utc_dt = HORIZON_START + timedelta(hours=k)
        vals = truth.system_values(utc_dt)
        sys_rows.append({"utc_time": utc_dt.strftime("%Y-%m-%d %H:%M"),
                         "values": {c: fmt(c, vals[c]) for c in SYS_COLUMNS}})
    protected = set(range(4)) | set(range(len(sys_rows) - 4, len(sys_rows)))
    total_blanks += blank_rows(rng, sys_rows, protected, SYS_COLUMNS, 0.014)
    write_csv(out / "system.csv", ["utc_time"] + SYS_COLUMNS,
              [{"utc_time": r["utc_time"], **r["values"]} for r in sys_rows])
    total_rows += len(sys_rows)
    total_values += len(sys_rows) * len(SYS_COLUMNS)
    total_cells += len(sys_rows) * len(SYS_COLUMNS)

    # ---- history exports (7 local days) ----
    hist_dir = out / "history"
    hist_rows_count = 0
    hist_values_count = 0
    for sub_i in range(1, 13):
        sub = "sub-%02d" % sub_i
        rng = random.Random(seed + 55501 * sub_i)
        tz = ZoneInfo(ZONE_BY_SUB[sub])
        rows = []
        day = HISTORY_START.astimezone(tz).date()
        end_day = HORIZON_START.astimezone(tz).date()
        while day <= end_day:
            for h in range(24):
                naive = datetime(day.year, day.month, day.day, h, 0, 0)
                utc_dt = naive.replace(tzinfo=tz).astimezone(UTC)
                vals = truth.values(sub_i, utc_dt)
                rows.append({"local_time": naive.strftime("%Y-%m-%d %H:%M"),
                             "values": {c: fmt(c, vals[c]) for c in SUB_COLUMNS}})
            day += timedelta(days=1)
        protected = set(range(2)) | set(range(len(rows) - 2, len(rows)))
        total_blanks += blank_rows(rng, rows, protected, SUB_COLUMNS, 0.014)
        write_csv(hist_dir / (sub + ".csv"), ["local_time"] + SUB_COLUMNS,
                  [{"local_time": r["local_time"], **r["values"]} for r in rows])
        hist_rows_count += len(rows)
        hist_values_count += len(rows) * len(SUB_COLUMNS)
        total_rows += len(rows)
        total_cells += len(rows) * len(SUB_COLUMNS)
        total_values += len(rows) * len(SUB_COLUMNS)
    rng = random.Random(seed + 77773)
    sys_hist = []
    for k in range(168):
        utc_dt = HISTORY_START + timedelta(hours=k)
        vals = truth.system_values(utc_dt)
        sys_hist.append({"utc_time": utc_dt.strftime("%Y-%m-%d %H:%M"),
                         "values": {c: fmt(c, vals[c]) for c in SYS_COLUMNS}})
    protected = set(range(2)) | set(range(len(sys_hist) - 2, len(sys_hist)))
    total_blanks += blank_rows(rng, sys_hist, protected, SYS_COLUMNS, 0.014)
    write_csv(hist_dir / "system.csv", ["utc_time"] + SYS_COLUMNS,
              [{"utc_time": r["utc_time"], **r["values"]} for r in sys_hist])
    hist_rows_count += len(sys_hist)
    hist_values_count += len(sys_hist) * len(SYS_COLUMNS)
    total_rows += len(sys_hist)
    total_cells += len(sys_hist) * len(SYS_COLUMNS)
    total_values += len(sys_hist) * len(SYS_COLUMNS)

    # ---- README ----
    readme = """# GridShift legacy exports (synthetic)

This directory holds hourly exports of the retired GridShift dispatch pipeline.
All values are synthetic; no real grid, market or customer data is included.

* substation files: sub-XX/<YYYY-MM-DD>.csv, columns local_time + 83 series columns.
  local_time is naive wall-clock time of the substation timezone (no offset). Each
  file carries the 24 labels 00:00..23:00 of that local calendar day. On a
  spring-forward day the skipped label is still present and is a phantom row; on a
  fall-back day the repeated hour appears only once (its second occurrence is absent).
* system.csv: utc_time (naive UTC) + 4 system series, one row per UTC hour of the
  canonical window 2026-03-20T00:00Z .. 2026-04-19T00:00Z.
* history/: the same layout exported on the local days that cover the UTC history window
  2026-03-13T00:00Z .. 2026-03-20T00:00Z (168 UTC hours; padding rows outside are ignored).
* params/: static substation and resource data (already canonical, not migrated).
* series_catalog.csv: canonical series ids, kinds, units and conversion scales.

Empty cells are missing values. Timezone of each substation: params/substations.csv.
"""
    (out / "README.md").write_text(readme, encoding="utf-8")

    # ---- manifest ----
    files = sorted(p for p in out.rglob("*") if p.is_file() and p.name != "legacy_manifest.json")
    for p in files:
        rel = p.relative_to(out).as_posix()
        manifest["files"][rel] = {"bytes": p.stat().st_size,
                                  "sha256": hashlib.sha256(p.read_bytes()).hexdigest()}
    manifest["counts"] = {
        "series_total": len(cat),
        "series_substation_columns": len(SUB_COLUMNS),
        "series_system_columns": len(SYS_COLUMNS),
        "resources": len(res_rows),
        "substations": len(sub_rows),
        "files": len(files),
        "legacy_rows_total": total_rows,
        "legacy_cells_total": total_cells,
        "legacy_values_present": total_values - total_blanks,
        "legacy_blank_cells": total_blanks,
        "horizon_hours": n_horizon_h,
        "horizon_steps_15m": n_horizon_h * 4,
        "expected_observations_15m": len(cat) * n_horizon_h * 4,
        "history_rows_per_series": 168,
        "expected_history_rows": len(cat) * 168,
    }
    (out / "legacy_manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=20260320)
    args = ap.parse_args(argv)
    manifest = generate(args.out, args.seed)
    print(json.dumps(manifest["counts"], indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
