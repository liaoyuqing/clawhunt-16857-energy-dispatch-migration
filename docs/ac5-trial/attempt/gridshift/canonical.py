"""Canonical calendar / DST repair and filled series reconstruction for GridShift."""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
HORIZON_START = datetime(2026, 3, 20, tzinfo=UTC)
HORIZON_END = datetime(2026, 4, 19, tzinfo=UTC)
HORIZON_HOURS = 720
HISTORY_START = datetime(2026, 3, 13, tzinfo=UTC)
HISTORY_END = HORIZON_START
HISTORY_HOURS = 168
STEPS_15M = 2880
SYSTEM_COLUMNS = ["PRICE_CENTS", "RESERVE_PRICE", "LOSS_FACTOR", "CARBON_INTENSITY"]


def _read_csv(path):
    with Path(path).open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def read_catalog(legacy_dir):
    return _read_csv(Path(legacy_dir) / "series_catalog.csv")


def read_substations(legacy_dir):
    rows = _read_csv(Path(legacy_dir) / "params" / "substations.csv")
    return {r["substation"]: r for r in rows}


def read_resources(legacy_dir):
    return _read_csv(Path(legacy_dir) / "params" / "resources.csv")


def parse_local(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M")


def parse_utc_naive(text):
    return datetime.strptime(text.strip(), "%Y-%m-%d %H:%M").replace(tzinfo=UTC)


def _utc_instants(naive, tz):
    """Return (exists, [utc fold0, utc fold1 if ambiguous])."""
    dt0 = naive.replace(tzinfo=tz, fold=0)
    utc0 = dt0.astimezone(UTC)
    if utc0.astimezone(tz).replace(tzinfo=None) != naive:
        return False, [utc0]
    utc1 = naive.replace(tzinfo=tz, fold=1).astimezone(UTC)
    if utc1 != utc0:
        return True, [utc0, utc1]
    return True, [utc0]


def fill_values(values, scale):
    """Fill None items with linear interpolation over index; returns (scaled list, filled count)."""
    n = len(values)
    filled = sum(1 for v in values if v is None)
    if not n:
        return [], 0
    prev = [-1] * n
    last = -1
    for i, v in enumerate(values):
        if v is not None:
            last = i
        prev[i] = last
    nxt = [-1] * n
    last = -1
    for i in range(n - 1, -1, -1):
        if values[i] is not None:
            last = i
        nxt[i] = last
    out = [0.0] * n
    for i, v in enumerate(values):
        if v is not None:
            out[i] = v
            continue
        l = prev[i]
        r = nxt[i]
        if l >= 0 and r >= 0:
            out[i] = values[l] + (values[r] - values[l]) * (i - l) / (r - l)
        elif l >= 0:
            out[i] = values[l]
        elif r >= 0:
            out[i] = values[r]
        else:
            out[i] = 0.0
    return [v * scale for v in out], filled


def build_canonical(legacy_dir):
    """Read and repair all legacy exports, returning canonical hourly arrays + counters."""
    legacy_dir = Path(legacy_dir)
    catalog = read_catalog(legacy_dir)
    substations = read_substations(legacy_dir)
    subs = list(substations.keys())
    sub_series = {s: [] for s in subs}
    sys_series = []
    for r in catalog:
        item = dict(r)
        item["scale"] = float(item["scale"])
        if item["source"] == "substation":
            sub_series[item["substation"]].append(item)
        else:
            sys_series.append(item)

    stats = {
        "legacy_files_read": 0,
        "horizon_day_rows": 0,
        "history_sub_rows_in_window": 0,
        "history_system_rows_in_window": 0,
        "system_rows": 0,
        "phantom_rows_dropped": 0,
        "phantom_cells_dropped": 0,
        "repeated_rows_reconstructed": 0,
        "repeated_cells_reconstructed": 0,
        "padding_rows_dropped": 0,
        "duplicate_rows": 0,
        "missing_cells_filled_horizon": 0,
        "missing_cells_filled_history": 0,
    }

    horizon = {}
    history = {}

    for sub in subs:
        tz = ZoneInfo(substations[sub]["timezone"])
        items = sub_series[sub]
        ncols = len(items)
        by_utc = {}
        for path in sorted((legacy_dir / sub).glob("*.csv")):
            rows = _read_csv(path)
            stats["legacy_files_read"] += 1
            stats["horizon_day_rows"] += len(rows)
            for row in rows:
                naive = parse_local(row["local_time"])
                exists, instants = _utc_instants(naive, tz)
                if not exists:
                    stats["phantom_rows_dropped"] += 1
                    stats["phantom_cells_dropped"] += ncols
                    continue
                if len(instants) > 1 and HORIZON_START <= instants[1] < HORIZON_END:
                    stats["repeated_rows_reconstructed"] += 1
                    stats["repeated_cells_reconstructed"] += ncols
                for j, utc in enumerate(instants):
                    if HORIZON_START <= utc < HORIZON_END:
                        if utc in by_utc:
                            stats["duplicate_rows"] += 1
                        else:
                            by_utc[utc] = row
                    elif j == 0:
                        stats["padding_rows_dropped"] += 1
        for item in items:
            col = item["legacy_column"]
            raw = []
            for h in range(HORIZON_HOURS):
                row = by_utc.get(HORIZON_START + timedelta(hours=h))
                if row is None:
                    raw.append(None)
                    continue
                text = row.get(col, "")
                raw.append(None if text is None or text.strip() == "" else float(text))
            vals, filled = fill_values(raw, item["scale"])
            stats["missing_cells_filled_horizon"] += filled
            horizon[item["series_id"]] = vals

        # history for this substation
        by_utc_h = {}
        hist_path = legacy_dir / "history" / (sub + ".csv")
        rows = _read_csv(hist_path)
        stats["legacy_files_read"] += 1
        for row in rows:
            naive = parse_local(row["local_time"])
            exists, instants = _utc_instants(naive, tz)
            if not exists:
                continue
            for utc in instants:
                if HISTORY_START <= utc < HISTORY_END:
                    if utc not in by_utc_h:
                        by_utc_h[utc] = row
                        stats["history_sub_rows_in_window"] += 1
        for item in items:
            col = item["legacy_column"]
            raw = []
            for h in range(HISTORY_HOURS):
                row = by_utc_h.get(HISTORY_START + timedelta(hours=h))
                if row is None:
                    raw.append(None)
                    continue
                text = row.get(col, "")
                raw.append(None if text is None or text.strip() == "" else float(text))
            vals, filled = fill_values(raw, item["scale"])
            stats["missing_cells_filled_history"] += filled
            history[item["series_id"]] = vals

    # system horizon
    sys_rows = _read_csv(legacy_dir / "system.csv")
    stats["legacy_files_read"] += 1
    stats["system_rows"] = len(sys_rows)
    by_utc_s = {}
    for row in sys_rows:
        utc = parse_utc_naive(row["utc_time"])
        if HORIZON_START <= utc < HORIZON_END:
            by_utc_s.setdefault(utc, row)
    for item in sys_series:
        col = item["legacy_column"]
        raw = []
        for h in range(HORIZON_HOURS):
            row = by_utc_s.get(HORIZON_START + timedelta(hours=h))
            if row is None:
                raw.append(None)
                continue
            text = row.get(col, "")
            raw.append(None if text is None or text.strip() == "" else float(text))
        vals, filled = fill_values(raw, item["scale"])
        stats["missing_cells_filled_horizon"] += filled
        horizon[item["series_id"]] = vals

    # system history
    hs_rows = _read_csv(legacy_dir / "history" / "system.csv")
    stats["legacy_files_read"] += 1
    by_utc_hs = {}
    for row in hs_rows:
        utc = parse_utc_naive(row["utc_time"])
        if HISTORY_START <= utc < HISTORY_END:
            if utc not in by_utc_hs:
                by_utc_hs[utc] = row
                stats["history_system_rows_in_window"] += 1
    for item in sys_series:
        col = item["legacy_column"]
        raw = []
        for h in range(HISTORY_HOURS):
            row = by_utc_hs.get(HISTORY_START + timedelta(hours=h))
            if row is None:
                raw.append(None)
                continue
            text = row.get(col, "")
            raw.append(None if text is None or text.strip() == "" else float(text))
        vals, filled = fill_values(raw, item["scale"])
        stats["missing_cells_filled_history"] += filled
        history[item["series_id"]] = vals

    stats["legacy_rows_read"] = (
        stats["horizon_day_rows"]
        + stats["system_rows"]
        + stats["history_sub_rows_in_window"]
        + stats["history_system_rows_in_window"]
    )
    return {
        "catalog": catalog,
        "substations": substations,
        "sub_series": sub_series,
        "sys_series": sys_series,
        "horizon": horizon,
        "history": history,
        "stats": stats,
    }


def compute_dst_days(substations):
    out = []
    start_date = (HORIZON_START - timedelta(days=2)).date()
    end_date = (HORIZON_END + timedelta(days=2)).date()
    for tzname in sorted(set(r["timezone"] for r in substations.values())):
        tz = ZoneInfo(tzname)
        d = start_date
        while d <= end_date:
            s = datetime(d.year, d.month, d.day, tzinfo=tz).astimezone(UTC)
            nd = d + timedelta(days=1)
            e = datetime(nd.year, nd.month, nd.day, tzinfo=tz).astimezone(UTC)
            hours = (e - s).total_seconds() / 3600.0
            if s >= HORIZON_START and e <= HORIZON_END and abs(hours - 24.0) > 1e-9:
                out.append({"timezone": tzname, "local_date": d.isoformat(), "hours": int(round(hours))})
            d = nd
    out.sort(key=lambda x: (x["local_date"], x["timezone"]))
    return out


def kind_counts(catalog):
    counts = {}
    for r in catalog:
        counts[r["kind"]] = counts.get(r["kind"], 0) + 1
    return {k: counts[k] for k in sorted(counts)}


def scaled_kinds(catalog):
    agg = {}
    for r in catalog:
        scale = float(r["scale"])
        if abs(scale - 1.0) > 1e-12:
            entry = agg.setdefault(r["kind"], {"kind": r["kind"], "scale": scale, "series": 0})
            entry["series"] += 1
    return [agg[k] for k in sorted(agg)]
