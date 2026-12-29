"""Read the legacy hourly exports and build the canonical hourly/15-minute series."""
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import (HISTORY_HOURS, HISTORY_START, HORIZON_END, HORIZON_HOURS, HORIZON_START,
                     STEPS_15M, STEPS_PER_HOUR, ZONES)

UTC = timezone.utc


def _parse_local(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M")


def _parse_utc(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def load_catalog(legacy_dir):
    path = Path(legacy_dir) / "series_catalog.csv"
    rows = []
    with path.open("r", encoding="utf-8", newline="") as fh:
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
                val = r.get(key, "")
                item[key] = float(val) if val not in ("", None) else None
            resources.append(item)
    return subs, resources


def fill_missing(values):
    """Linear interpolation between nearest valid hours; hold at the edges; zero if empty."""
    n = len(values)
    out = list(values)
    valid = [i for i, v in enumerate(values) if v is not None]
    if not valid:
        return [0.0] * n, n
    missing = 0
    for i in range(n):
        if out[i] is not None:
            continue
        missing += 1
        left = None
        right = None
        for j in valid:
            if j < i:
                left = j
            elif j > i:
                right = j
                break
        if left is not None and right is not None:
            v0, v1 = values[left], values[right]
            out[i] = v0 + (v1 - v0) * (i - left) / float(right - left)
        elif left is not None:
            out[i] = values[left]
        else:
            out[i] = values[right]
    return out, missing


class Dataset:
    def __init__(self):
        self.catalog = []
        self.obs = {}       # series_id -> list[float] length 2880
        self.history = {}   # series_id -> list[float] length 168
        self.report = {}


def _read_sub_horizon(legacy_dir, sub, cols, counts):
    """Return {series_id: [720 hourly]} and counts for one substation's horizon files."""
    zone = ZoneInfo(ZONES[sub])
    hour_values = {}  # utc datetime -> {col: float|None}
    files = sorted((Path(legacy_dir) / sub).glob("*.csv"))
    counts["legacy_files_read"] += len(files)
    for path in files:
        with path.open("r", encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                counts["legacy_rows_read"] += 1
                local = _parse_local(row["local_time"])
                utc0 = local.replace(tzinfo=zone, fold=0).astimezone(UTC)
                back = utc0.astimezone(zone).replace(tzinfo=None)
                if back != local:
                    counts["phantom_rows_dropped"] += 1
                    counts["phantom_cells_dropped"] += len(cols)
                    continue
                vals = {c: (float(row[c]) if row.get(c, "").strip() != "" else None) for c in cols}
                in_window = HORIZON_START <= utc0 < HORIZON_END
                if in_window:
                    if utc0 in hour_values:
                        counts["duplicate_rows"] += 1
                    hour_values[utc0] = vals
                else:
                    counts["padding_rows_dropped"] += 1
                # second occurrence of an ambiguous local hour is absent from legacy
                utc1 = local.replace(tzinfo=zone, fold=1).astimezone(UTC)
                if utc1 != utc0 and utc1.astimezone(zone).replace(tzinfo=None) == local:
                    if HORIZON_START <= utc1 < HORIZON_END:
                        hour_values[utc1] = dict(vals)
                        counts["repeated_rows_reconstructed"] += 1
                        counts["repeated_cells_reconstructed"] += len(cols)
    hours = [HORIZON_START + timedelta(hours=h) for h in range(HORIZON_HOURS)]
    out = {}
    for c in cols:
        raw = [hour_values.get(h, {}).get(c) for h in hours]
        filled, missing = fill_missing(raw)
        counts["missing_cells_filled_horizon"] += missing
        out[c] = filled
    return out


def _read_sub_history(legacy_dir, sub, cols, counts):
    zone = ZoneInfo(ZONES[sub])
    path = Path(legacy_dir) / "history" / (sub + ".csv")
    counts["legacy_files_read"] += 1
    hour_values = {}
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            counts["legacy_rows_read"] += 1
            local = _parse_local(row["local_time"])
            utc = local.replace(tzinfo=zone).astimezone(UTC)
            vals = {c: (float(row[c]) if row.get(c, "").strip() != "" else None) for c in cols}
            if HISTORY_START <= utc < HISTORY_START + timedelta(hours=HISTORY_HOURS):
                hour_values[utc] = vals
    hours = [HISTORY_START + timedelta(hours=h) for h in range(HISTORY_HOURS)]
    out = {}
    for c in cols:
        raw = [hour_values.get(h, {}).get(c) for h in hours]
        filled, missing = fill_missing(raw)
        counts["missing_cells_filled_history"] += missing
        out[c] = filled
    return out


def _read_system(legacy_dir, cols, h0, hours, counts, filename):
    key = "utc_time"
    hour_values = {}
    path = Path(legacy_dir) / filename
    counts["legacy_files_read"] += 1
    with path.open("r", encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            counts["legacy_rows_read"] += 1
            utc = _parse_utc(row[key])
            vals = {c: (float(row[c]) if row.get(c, "").strip() != "" else None) for c in cols}
            hour_values[utc] = vals
    ts = [h0 + timedelta(hours=h) for h in range(hours)]
    out = {}
    for c in cols:
        raw = [hour_values.get(t, {}).get(c) for t in ts]
        filled, missing = fill_missing(raw)
        out[c] = filled
        counts["missing_cells_filled_horizon" if filename == "system.csv" else "missing_cells_filled_history"] += missing
    return out


def _dst_days():
    """Completely covered local calendar days inside the UTC window with 23 or 25 hours."""
    from datetime import date
    result = []
    for zone_name in sorted(set(ZONES.values())):
        zone = ZoneInfo(zone_name)
        day = HORIZON_START.astimezone(zone).date() - timedelta(days=1)
        last = HORIZON_END.astimezone(zone).date() + timedelta(days=1)
        while day <= last:
            nxt = day + timedelta(days=1)
            start_local = datetime(day.year, day.month, day.day, tzinfo=zone)
            end_local = datetime(nxt.year, nxt.month, nxt.day, tzinfo=zone)
            start_utc = start_local.astimezone(UTC)
            end_utc = end_local.astimezone(UTC)
            hours = int((end_utc - start_utc).total_seconds() // 3600)
            if hours != 24 and start_utc >= HORIZON_START and end_utc <= HORIZON_END:
                result.append({"timezone": zone_name, "local_date": day.isoformat(), "hours": hours})
            day = nxt
    return result


def build_dataset(legacy_dir):
    legacy_dir = Path(legacy_dir)
    ds = Dataset()
    catalog = load_catalog(legacy_dir)
    ds.catalog = catalog
    counts = {
        "legacy_files_read": 0, "legacy_rows_read": 0,
        "phantom_rows_dropped": 0, "phantom_cells_dropped": 0,
        "repeated_rows_reconstructed": 0, "repeated_cells_reconstructed": 0,
        "padding_rows_dropped": 0, "duplicate_rows": 0,
        "missing_cells_filled_horizon": 0, "missing_cells_filled_history": 0,
    }
    by_sub = {}
    sys_rows = []
    for r in catalog:
        if r["source"] == "system":
            sys_rows.append(r)
        else:
            by_sub.setdefault(r["substation"], []).append(r)
    # substations
    for sub, rows in sorted(by_sub.items()):
        cols = [r["legacy_column"] for r in rows]
        horizon = _read_sub_horizon(legacy_dir, sub, cols, counts)
        history = _read_sub_history(legacy_dir, sub, cols, counts)
        for r in rows:
            c = r["legacy_column"]
            scale = r["scale"]
            hourly = [v * scale for v in horizon[c]]
            ds.obs[r["series_id"]] = [v for v in hourly for _ in range(STEPS_PER_HOUR)]
            ds.history[r["series_id"]] = [v * scale for v in history[c]]
    # system series
    sys_cols = [r["legacy_column"] for r in sys_rows]
    horizon = _read_system(legacy_dir, sys_cols, HORIZON_START, HORIZON_HOURS, counts, "system.csv")
    history = _read_system(legacy_dir, sys_cols, HISTORY_START, HISTORY_HOURS, counts, "history/system.csv")
    for r in sys_rows:
        c = r["legacy_column"]
        scale = r["scale"]
        hourly = [v * scale for v in horizon[c]]
        ds.obs[r["series_id"]] = [v for v in hourly for _ in range(STEPS_PER_HOUR)]
        ds.history[r["series_id"]] = [v * scale for v in history[c]]

    kinds = {}
    scaled = {}
    for r in catalog:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        if r["scale"] != 1.0:
            key = (r["kind"], r["scale"])
            scaled[key] = scaled.get(key, 0) + 1
    counts.update({
        "series_total": len(catalog),
        "kinds": dict(sorted(kinds.items())),
        "horizon_hours": HORIZON_HOURS,
        "horizon_steps_15m": STEPS_15M,
        "observations_written": len(catalog) * STEPS_15M,
        "history_rows_written": len(catalog) * HISTORY_HOURS,
        "dst_days": _dst_days(),
        "scaled_kinds": [{"kind": k[0], "scale": k[1], "series": v} for k, v in sorted(scaled.items())],
    })
    # report fields
    ds.report = {
        "schema_version": "1.0",
        "horizon": {"start_utc": HORIZON_START.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "end_utc": HORIZON_END.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "hours": HORIZON_HOURS, "steps_15m": STEPS_15M},
        "history": {"start_utc": HISTORY_START.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "hours": HISTORY_HOURS},
        "series_total": counts["series_total"],
        "kinds": counts["kinds"],
        "legacy_files_read": counts["legacy_files_read"],
        "legacy_rows_read": counts["legacy_rows_read"],
        "phantom_rows_dropped": counts["phantom_rows_dropped"],
        "phantom_cells_dropped": counts["phantom_cells_dropped"],
        "repeated_rows_reconstructed": counts["repeated_rows_reconstructed"],
        "repeated_cells_reconstructed": counts["repeated_cells_reconstructed"],
        "padding_rows_dropped": counts["padding_rows_dropped"],
        "duplicate_rows": counts["duplicate_rows"],
        "missing_cells_filled_horizon": counts["missing_cells_filled_horizon"],
        "missing_cells_filled_history": counts["missing_cells_filled_history"],
        "observations_written": counts["observations_written"],
        "history_rows_written": counts["history_rows_written"],
        "dst_days": counts["dst_days"],
        "scaled_kinds": counts["scaled_kinds"],
        "fill_policy": "linear interpolation between nearest valid UTC hours; hold at edges",
        "expansion_policy": "zero-order hold, each hourly value repeated on its four 15-minute steps",
    }
    return ds
