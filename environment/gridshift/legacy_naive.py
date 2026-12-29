"""Legacy GridShift v1 pipeline.

Known defects (this is the baseline the task asks you to upgrade):
  * naive local timestamps are treated as UTC; DST rows are neither dropped nor rebuilt
  * catalog scales are ignored and blank cells are dropped instead of interpolated
  * only 30 local day files are read, the horizon is misaligned and history is not migrated
  * dispatch ignores ramp / min up-down / reserve / battery SOC / tie-line limits
"""
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import psycopg

from .common import DEFAULT_DSN, DEFAULT_LEGACY_DIR, DEFAULT_OUT_DIR, HORIZON_HOURS, HORIZON_START, SUBSTATIONS

UTC = timezone.utc


def connect(dsn):
    return psycopg.connect(dsn)


def migrate(legacy_dir, dsn, out_dir):
    legacy_dir = Path(legacy_dir)
    catalog = list(csv.DictReader((legacy_dir / "series_catalog.csv").open("r", encoding="utf-8", newline="")))
    conn = connect(dsn)
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS observations_15m")
        cur.execute("DROP TABLE IF EXISTS history_hourly")
        cur.execute("DROP TABLE IF EXISTS series_catalog")
        cur.execute("CREATE TABLE series_catalog (series_id text, kind text, substation text, legacy_column text, unit text, scale double precision)")
        cur.execute("CREATE TABLE observations_15m (series_id text, ts_utc timestamptz, value double precision)")
        for r in catalog:
            cur.execute("INSERT INTO series_catalog VALUES (%s,%s,%s,%s,%s,%s)",
                        (r["series_id"], r["kind"], r["substation"], r["legacy_column"], r["unit"], float(r["scale"])))
        by_sub = {}
        for r in catalog:
            if r["source"] == "substation":
                by_sub.setdefault(r["substation"], []).append(r)
        count = 0
        written = 0
        buf = []
        with cur.copy("COPY observations_15m (series_id, ts_utc, value) FROM STDIN") as cp:
            for sub in SUBSTATIONS:
                files = sorted((legacy_dir / sub).glob("*.csv"))[:30]
                rows = []
                for path in files:
                    with path.open("r", encoding="utf-8", newline="") as fh:
                        rows.extend(list(csv.DictReader(fh)))
                count += len(rows)
                for r in by_sub[sub]:
                    col = r["legacy_column"]
                    for row in rows:
                        raw = row.get(col, "")
                        if raw.strip() == "":
                            continue  # legacy behaviour: silently drop missing values
                        ts = datetime.strptime(row["local_time"], "%Y-%m-%d %H:%M").replace(tzinfo=UTC)
                        for k in range(4):
                            buf.append("%s\t%s\t%r\n" % (r["series_id"],
                                    (ts + timedelta(minutes=15 * k)).strftime("%Y-%m-%dT%H:%M:%S+00:00"), float(raw)))
                            written += 1
                        if len(buf) >= 40000:
                            cp.write("".join(buf))
                            buf = []
            if buf:
                cp.write("".join(buf))
        conn.commit()
    conn.close()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {"schema_version": "0.9-legacy", "horizon": {"hours": HORIZON_HOURS},
              "series_total": len(catalog), "legacy_rows_read": count,
              "observations_written": written, "missing_cells_filled_horizon": 0,
              "dst_days": [], "note": "legacy v1 pipeline; upgrade required"}
    (out / "migration_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("legacy migrate: %d rows, %d observations" % (count, written))
    return report


def solve(legacy_dir, dsn, out_dir):
    legacy_dir = Path(legacy_dir)
    params = list(csv.DictReader((legacy_dir / "params" / "resources.csv").open("r", encoding="utf-8", newline="")))
    conn = connect(dsn)
    demand = {}
    with conn.cursor() as cur:
        for sub in SUBSTATIONS:
            cur.execute("SELECT ts_utc, value FROM observations_15m o JOIN series_catalog c ON c.series_id=o.series_id "
                        "WHERE c.substation=%s AND c.kind='demand' ORDER BY ts_utc", (sub,))
            demand[sub] = [row[1] for row in cur.fetchall()]
    conn.close()
    hours = [HORIZON_START + timedelta(hours=h) for h in range(HORIZON_HOURS)]
    schedule = {}
    for r in params:
        rid = r["resource_id"]
        sub = r["substation"]
        base = demand.get(sub, [])
        vals = []
        for h in range(HORIZON_HOURS):
            d = base[h] if h < len(base) else 0.0
            if r["type"] == "thermal":
                vals.append(d / 12.0 if d else 0.0)  # legacy: split demand across thermal units only
            else:
                vals.append(0.0)
        schedule[rid] = vals
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "schedule.csv").open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["resource_id", "hour_utc", "p_mw"])
        for r in params:
            rid = r["resource_id"]
            for h in range(HORIZON_HOURS):
                w.writerow([rid, hours[h].strftime("%Y-%m-%dT%H:00:00Z"), "%.4f" % schedule[rid][h]])
    report = {"schema_version": "0.9-legacy", "status": "legacy", "objective_usd": 0.0,
              "schedule_rows": len(params) * HORIZON_HOURS, "solver": {"name": "legacy-split"}}
    (out / "dispatch_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("legacy solve: wrote %d rows" % report["schedule_rows"])
    return report


def verify(legacy_dir, dsn, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    report = {"schema_version": "0.9-legacy", "ok": True, "violations_count": 0, "note": "legacy verify is advisory only"}
    (out / "verify_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print("legacy verify: ok (advisory)")
    return report
