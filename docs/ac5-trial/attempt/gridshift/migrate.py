"""Migrate legacy exports into the canonical 15-minute PostgreSQL model."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import timedelta
from pathlib import Path

import psycopg

from .canonical import (
    HORIZON_HOURS,
    HORIZON_START,
    HISTORY_HOURS,
    HISTORY_START,
    STEPS_15M,
    build_canonical,
    compute_dst_days,
    kind_counts,
    scaled_kinds,
)


def _write_copy_file(path, series_ids, arrays, timestamps, repeat=1):
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        for sid in series_ids:
            vals = arrays[sid]
            lines = []
            for i, v in enumerate(vals):
                rv = repr(v)
                base = i * repeat
                for k in range(repeat):
                    lines.append("%s\t%s\t%s\n" % (sid, timestamps[base + k], rv))
            fh.write("".join(lines))


def _copy_file(cur, table, columns, path):
    sql = "COPY %s (%s) FROM STDIN" % (table, ", ".join(columns))
    with open(path, "rb") as fh:
        with cur.copy(sql) as copy:
            while True:
                chunk = fh.read(1 << 20)
                if not chunk:
                    break
                copy.write(chunk)


def migrate(legacy_dir, dsn, out_dir):
    legacy_dir = Path(legacy_dir)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    canon = build_canonical(legacy_dir)
    catalog = canon["catalog"]
    horizon = canon["horizon"]
    history = canon["history"]
    stats = canon["stats"]

    series_ids = [r["series_id"] for r in catalog]
    horizon_ts = [HORIZON_START + timedelta(minutes=15 * i) for i in range(STEPS_15M)]
    history_ts = [HISTORY_START + timedelta(hours=h) for h in range(HISTORY_HOURS)]
    horizon_ts_s = [t.strftime("%Y-%m-%d %H:%M:%S+00") for t in horizon_ts]
    history_ts_s = [t.strftime("%Y-%m-%d %H:%M:%S+00") for t in history_ts]

    tmpdir = tempfile.mkdtemp(prefix="gridshift_migrate_")
    obs_path = os.path.join(tmpdir, "observations.txt")
    hist_path = os.path.join(tmpdir, "history.txt")
    try:
        _write_copy_file(obs_path, series_ids, horizon, horizon_ts_s, repeat=4)
        _write_copy_file(hist_path, series_ids, history, history_ts_s)

        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL synchronous_commit = off")
                cur.execute("DROP TABLE IF EXISTS observations_15m")
                cur.execute("DROP TABLE IF EXISTS history_hourly")
                cur.execute("DROP TABLE IF EXISTS series_catalog")
                cur.execute(
                    "CREATE TABLE series_catalog ("
                    "series_id text, kind text, substation text, source text, "
                    "legacy_column text, unit text, scale double precision)"
                )
                cur.execute(
                    "CREATE TABLE observations_15m ("
                    "series_id text, ts_utc timestamptz, value double precision)"
                )
                cur.execute(
                    "CREATE TABLE history_hourly ("
                    "series_id text, ts_utc timestamptz, value double precision)"
                )
                cur.executemany(
                    "INSERT INTO series_catalog VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    [
                        (
                            r["series_id"],
                            r["kind"],
                            r["substation"],
                            r["source"],
                            r["legacy_column"],
                            r["unit"],
                            float(r["scale"]),
                        )
                        for r in catalog
                    ],
                )
                _copy_file(cur, "observations_15m", ["series_id", "ts_utc", "value"], obs_path)
                _copy_file(cur, "history_hourly", ["series_id", "ts_utc", "value"], hist_path)
                cur.execute("CREATE INDEX idx_obs_series_ts ON observations_15m (series_id, ts_utc)")
                cur.execute("CREATE INDEX idx_hist_series_ts ON history_hourly (series_id, ts_utc)")
                cur.execute("SELECT count(*) FROM observations_15m")
                obs_count = cur.fetchone()[0]
                cur.execute("SELECT count(*) FROM history_hourly")
                hist_count = cur.fetchone()[0]
            conn.commit()
    finally:
        for p in (obs_path, hist_path):
            try:
                os.remove(p)
            except OSError:
                pass
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass

    report = {
        "schema_version": "1.0",
        "horizon": {
            "start_utc": "2026-03-20T00:00:00Z",
            "end_utc": "2026-04-19T00:00:00Z",
            "hours": HORIZON_HOURS,
            "steps_15m": STEPS_15M,
        },
        "history": {
            "start_utc": "2026-03-13T00:00:00Z",
            "end_utc": "2026-03-20T00:00:00Z",
            "hours": HISTORY_HOURS,
        },
        "series_total": len(catalog),
        "kinds": kind_counts(catalog),
        "legacy_files_read": stats["legacy_files_read"],
        "legacy_rows_read": stats["legacy_rows_read"],
        "phantom_rows_dropped": stats["phantom_rows_dropped"],
        "phantom_cells_dropped": stats["phantom_cells_dropped"],
        "repeated_rows_reconstructed": stats["repeated_rows_reconstructed"],
        "repeated_cells_reconstructed": stats["repeated_cells_reconstructed"],
        "padding_rows_dropped": stats["padding_rows_dropped"],
        "duplicate_rows": stats["duplicate_rows"],
        "missing_cells_filled_horizon": stats["missing_cells_filled_horizon"],
        "missing_cells_filled_history": stats["missing_cells_filled_history"],
        "observations_written": obs_count,
        "history_rows_written": hist_count,
        "dst_days": compute_dst_days(canon["substations"]),
        "scaled_kinds": scaled_kinds(catalog),
    }
    (out / "migration_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        "migrate: %d series, %d observations, %d history rows, %d fill/phantom/repair counters"
        % (len(catalog), obs_count, hist_count, stats["missing_cells_filled_horizon"] )
    )
    return report
