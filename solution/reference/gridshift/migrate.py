"""python -m gridshift migrate: legacy exports -> PostgreSQL canonical tables."""
import json
import time
from pathlib import Path

from . import db
from .legacy import build_dataset


def run_migrate(legacy_dir, dsn, out_dir):
    started = time.time()
    dataset = build_dataset(legacy_dir)
    conn = db.connect(dsn)
    try:
        db.reset_schema(conn)
        db.load_catalog(conn, dataset.catalog)
        db.load_observations(conn, dataset.catalog, dataset.obs)
        db.load_history(conn, dataset.catalog, dataset.history)
        with conn.cursor() as cur:
            cur.execute("INSERT INTO migration_meta (key, value) VALUES (%s, %s), (%s, %s)",
                        ("schema_version", "1.0", "report", json.dumps(dataset.report, sort_keys=True)))
        conn.commit()
    finally:
        conn.close()
    report = dict(dataset.report)
    report["runtime_seconds"] = round(time.time() - started, 3)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "migration_report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("migrated %d series, %d observations, %d history rows in %.1fs" % (
        report["series_total"], report["observations_written"], report["history_rows_written"],
        report["runtime_seconds"]))
    return report
