"""Hidden grading suite for the GridShift B4 energy-dispatch migration task.

Reward is 1 only when every test passes.  The suite runs the candidate CLI
(python -m gridshift migrate|solve|verify) as a black box, inspects the
PostgreSQL tables directly, and re-checks every schedule constraint with the
independent oracle module.
"""
import csv
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oracle

APP = Path(os.environ.get("GRIDSHIFT_APP_DIR", "/app"))
LEGACY = Path(os.environ.get("GRIDSHIFT_LEGACY_DIR", str(APP / "legacy")))
OUT = Path(os.environ.get("GRIDSHIFT_OUT_DIR", str(APP / "out")))
DSN = os.environ.get("GRIDSHIFT_DSN", "postgresql://gridshift@db:5432/gridshift")
UTC = timezone.utc


def run_cli(command, timeout=1200):
    cmd = [sys.executable, "-m", "gridshift", command, "--legacy-dir", str(LEGACY),
           "--dsn", DSN, "--out", str(OUT)]
    started = time.time()
    env = dict(os.environ)
    env["PYTHONPATH"] = str(APP)
    proc = subprocess.run(cmd, cwd=str(APP), capture_output=True, text=True, timeout=timeout, env=env)
    return {"rc": proc.returncode, "stdout": proc.stdout[-4000:], "stderr": proc.stderr[-4000:],
            "seconds": round(time.time() - started, 2), "command": " ".join(cmd)}


def require_ok(result, label):
    assert result["rc"] == 0, "%s failed (exit %s)\nstdout:\n%s\nstderr:\n%s" % (
        label, result["rc"], result["stdout"], result["stderr"])


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def db_connect():
    import psycopg
    return psycopg.connect(DSN, autocommit=True)


@pytest.fixture(scope="session")
def dataset():
    return oracle.expected_dataset(LEGACY)


@pytest.fixture(scope="session")
def migrated(dataset):
    return run_cli("migrate")


@pytest.fixture(scope="session")
def conn(migrated):
    require_ok(migrated, "migrate")
    c = db_connect()
    yield c
    c.close()


@pytest.fixture(scope="session")
def solved(migrated, dataset):
    return run_cli("solve")


@pytest.fixture(scope="session")
def sched(solved):
    require_ok(solved, "solve")
    path = OUT / "schedule.csv"
    assert path.is_file(), "schedule.csv was not written"
    return oracle.load_schedule(path)


@pytest.fixture(scope="session")
def inputs(dataset):
    return oracle.hourly_inputs(dataset, LEGACY)[0]


@pytest.fixture(scope="session")
def params():
    return oracle.load_params(LEGACY)[1]


@pytest.fixture(scope="session")
def checked(sched, inputs, solved):
    return oracle.check_schedule(sched, inputs)


def fetch_series(conn, sid):
    with conn.cursor() as cur:
        cur.execute("SELECT ts_utc, value FROM observations_15m WHERE series_id = %s ORDER BY ts_utc", (sid,))
        return cur.fetchall()


def hour_quarters(conn, sid, hour_index):
    ts = oracle.HORIZON_START + timedelta(hours=hour_index)
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM observations_15m WHERE series_id=%s AND ts_utc >= %s AND ts_utc < %s ORDER BY ts_utc",
                    (sid, ts, ts + timedelta(hours=1)))
        return [r[0] for r in cur.fetchall()]


# --------------------------------------------------------------------------- migration
def test_migrate_cli_and_report(dataset, migrated):
    require_ok(migrated, "migrate")
    report = read_json(OUT / "migration_report.json")
    exp = dataset["counts"]
    assert report["schema_version"] == "1.0"
    assert report["horizon"]["hours"] == 720 and report["horizon"]["steps_15m"] == 2880
    assert report["series_total"] == 1000 == exp["series_total"]
    assert report["observations_written"] == 2880000 == exp["observations_written"]
    assert report["history_rows_written"] == 168000 == exp["history_rows_written"]
    assert report["legacy_rows_read"] == exp["legacy_rows_read"]
    assert report["legacy_files_read"] == exp["legacy_files_read"]
    assert report["phantom_rows_dropped"] == exp["phantom_rows_dropped"] == 6
    assert report["phantom_cells_dropped"] == exp["phantom_cells_dropped"] == 6 * 83
    assert report["repeated_rows_reconstructed"] == exp["repeated_rows_reconstructed"] == 6
    assert report["padding_rows_dropped"] == exp["padding_rows_dropped"]
    assert report["missing_cells_filled_horizon"] == exp["missing_cells_filled_horizon"]
    assert report["missing_cells_filled_history"] == exp["missing_cells_filled_history"]
    assert sorted(report["dst_days"], key=lambda x: (x["timezone"], x["local_date"])) == sorted(exp["dst_days"], key=lambda x: (x["timezone"], x["local_date"]))
    assert {d["local_date"]: d["hours"] for d in report["dst_days"]} == {"2026-03-29": 23, "2026-04-04": 25}
    assert report["kinds"] == exp["kinds"]


def test_catalog_table(conn, dataset):
    exp = {r["series_id"]: r for r in dataset["catalog"]}
    with conn.cursor() as cur:
        cur.execute("SELECT series_id, kind, substation, source, legacy_column, unit, scale FROM series_catalog")
        rows = cur.fetchall()
    assert len(rows) == 1000
    kinds = {}
    for sid, kind, sub, source, col, unit, scale in rows:
        r = exp[sid]
        assert (kind, sub, source, col, unit) == (r["kind"], r["substation"], r["source"], r["legacy_column"], r["unit"])
        assert abs(float(scale) - r["scale"]) < 1e-12
        kinds[kind] = kinds.get(kind, 0) + 1
    assert kinds == dataset["counts"]["kinds"]


def test_observations_shape(conn, dataset):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT series_id), min(ts_utc), max(ts_utc) FROM observations_15m")
        total, distinct, tmin, tmax = cur.fetchone()
        cur.execute("SELECT min(c), max(c) FROM (SELECT count(*) AS c FROM observations_15m GROUP BY series_id) t")
        cmin, cmax = cur.fetchone()
        cur.execute("SELECT count(*) FROM (SELECT ts_utc, count(*) AS n, lag(ts_utc) OVER (ORDER BY ts_utc) AS prev FROM observations_15m WHERE series_id='s0001' GROUP BY ts_utc) t "
                    "WHERE prev IS NOT NULL AND ts_utc - prev <> interval '15 minutes'")
        bad_steps = cur.fetchone()[0]
    assert total == 2880000 == dataset["counts"]["observations_written"]
    assert distinct == 1000 and cmin == 2880 and cmax == 2880
    assert tmin == datetime(2026, 3, 20, 0, 0, tzinfo=UTC)
    assert tmax == datetime(2026, 4, 18, 23, 45, tzinfo=UTC)
    assert bad_steps == 0, "15-minute spacing broken"


def test_history_shape(conn, dataset):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), count(DISTINCT series_id), min(ts_utc), max(ts_utc) FROM history_hourly")
        total, distinct, tmin, tmax = cur.fetchone()
        cur.execute("SELECT min(c), max(c) FROM (SELECT count(*) AS c FROM history_hourly GROUP BY series_id) t")
        cmin, cmax = cur.fetchone()
    assert total == 168000 == dataset["counts"]["history_rows_written"]
    assert distinct == 1000 and cmin == 168 and cmax == 168
    assert tmin == datetime(2026, 3, 13, 0, 0, tzinfo=UTC)
    assert tmax == datetime(2026, 3, 19, 23, 0, tzinfo=UTC)


def test_values_finite_and_not_null(conn):
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM observations_15m WHERE value IS NULL OR value = 'NaN'::float8 OR value = 'Infinity'::float8 OR value = '-Infinity'::float8")
        bad_obs = cur.fetchone()[0]
        cur.execute("SELECT count(*) FROM history_hourly WHERE value IS NULL OR value = 'NaN'::float8 OR value = 'Infinity'::float8 OR value = '-Infinity'::float8")
        bad_hist = cur.fetchone()[0]
    assert bad_obs == 0 and bad_hist == 0


def test_demand_scale_applied(conn, dataset):
    sid = dataset["col_to_sid"][("sub-03", "DEMAND_KW")]
    hours = [0, 137, 500, 719]
    rows = fetch_series(conn, sid)
    assert len(rows) == 2880
    for h in hours:
        assert abs(rows[h * 4][1] - dataset["hourly"][sid][h]) < 1e-6
        assert rows[h * 4][1] == rows[h * 4 + 3][1]
    raw_file = LEGACY / "sub-03" / "2026-03-20.csv"
    with raw_file.open("r", encoding="utf-8", newline="") as fh:
        candidates = [r for r in csv.DictReader(fh) if r["DEMAND_KW"].strip() and int(r["local_time"][11:13]) >= 1]
    assert candidates
    row = candidates[0]
    local_hour = int(row["local_time"][11:13])
    utc_hour = local_hour - 1   # Europe/Paris is UTC+1 on 2026-03-20; local 00:00 falls before the window
    idx = utc_hour * 4
    assert abs(float(row["DEMAND_KW"]) * 0.001 - rows[idx][1]) < 1e-6
    assert float(row["DEMAND_KW"]) > 50000 and rows[idx][1] < 2000


def test_system_price_scale_and_mapping(conn, dataset):
    sid = [r["series_id"] for r in dataset["catalog"] if r["kind"] == "system_price"][0]
    rows = fetch_series(conn, sid)
    assert len(rows) == 2880
    with (LEGACY / "system.csv").open("r", encoding="utf-8", newline="") as fh:
        sys_rows = list(csv.DictReader(fh))
    h = 100
    raw = sys_rows[h]["PRICE_CENTS"]
    assert raw.strip() != ""
    assert abs(float(raw) * 0.01 - rows[h * 4][1]) < 1e-6
    assert abs(rows[h * 4][1] - dataset["hourly"][sid][h]) < 1e-6
    assert 15.0 < rows[h * 4][1] < 150.0


def test_dst_spring_forward_phantom_dropped(conn, dataset):
    found = None
    for sub in ("sub-01", "sub-02", "sub-03", "sub-04", "sub-05", "sub-06"):
        with (LEGACY / sub / "2026-03-29.csv").open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            cols = [c for c in reader.fieldnames if c != "local_time"]
            day = {r["local_time"][11:]: r for r in reader}
        for col in cols:
            v1, v2, v3 = day["01:00"][col], day["02:00"][col], day["03:00"][col]
            if v1.strip() and v2.strip() and v3.strip() and v1 != v3:
                found = (sub, col, float(v1), float(v2), float(v3))
                break
        if found:
            break
    assert found is not None, "fixture expectation: a non-blank DST triple exists"
    sub, col, v1, v2, v3 = found
    assert v1 == v2, "fixture expectation: 02:00 is the phantom copy of 01:00"
    cat = {r["series_id"]: r for r in dataset["catalog"]}
    sid = dataset["col_to_sid"][(sub, col)]
    scale = cat[sid]["scale"]
    rows = fetch_series(conn, sid)
    base = 9 * 24  # 2026-03-29T00:00Z is nine 24-hour days after the horizon start
    # 2026-03-29T00:00Z -> local 01:00 (fold 0); 01:00Z -> local 03:00 (02:00 does not exist)
    for k in range(4):
        assert abs(rows[(base + 0) * 4 + k][1] - v1 * scale) < 1e-6
        assert abs(rows[(base + 1) * 4 + k][1] - v3 * scale) < 1e-6
    assert abs(v3 * scale - v2 * scale) > 1e-9, "phantom value must not be stored at UTC 01:00Z"


def test_dst_fall_back_repeated_hour_reconstructed(conn, dataset):
    sid = dataset["col_to_sid"][("sub-07", "DEMAND_KW")]
    rows = fetch_series(conn, sid)
    with (LEGACY / "sub-07" / "2026-04-04.csv").open("r", encoding="utf-8", newline="") as fh:
        day = {r["local_time"][11:]: r["DEMAND_KW"] for r in csv.DictReader(fh)}
    with (LEGACY / "sub-07" / "2026-04-05.csv").open("r", encoding="utf-8", newline="") as fh:
        next_day = {r["local_time"][11:]: r["DEMAND_KW"] for r in csv.DictReader(fh)}
    v23 = float(day["23:00"]) * 0.001
    # UTC 2026-04-05T02:00Z is 23:00 (fold 0, UTC-3); 03:00Z is 23:00 (fold 1, UTC-4, absent in legacy, held)
    idx = int((datetime(2026, 4, 5, 2, 0, tzinfo=UTC) - oracle.HORIZON_START).total_seconds() // 3600)
    for k in range(4):
        assert abs(rows[idx * 4 + k][1] - v23) < 1e-6
        assert abs(rows[(idx + 1) * 4 + k][1] - v23) < 1e-6
    # next hour 04:00Z is local 00:00 on 2026-04-05
    v00 = float(next_day["00:00"]) * 0.001
    for k in range(4):
        assert abs(rows[(idx + 2) * 4 + k][1] - v00) < 1e-6


def test_blank_interpolation_matches_oracle(conn, dataset):
    sid = dataset["col_to_sid"][("sub-02", "DEMAND_KW")]
    rows = fetch_series(conn, sid)
    exp = dataset["hourly"][sid]
    for h in range(720):
        assert abs(rows[h * 4][1] - exp[h]) < 1e-6, "hour %d differs from interpolated expectation" % h
    assert dataset["counts"]["missing_cells_filled_horizon"] > 0


def test_history_backfill_matches_oracle(conn, dataset):
    sid = dataset["col_to_sid"][("sub-04", "DEMAND_KW")]
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM history_hourly WHERE series_id=%s ORDER BY ts_utc", (sid,))
        vals = [r[0] for r in cur.fetchall()]
    exp = dataset["history"][sid]
    assert len(vals) == 168
    for h in range(168):
        assert abs(vals[h] - exp[h]) < 1e-6, "history hour %d differs from interpolated expectation" % h
    assert dataset["counts"]["missing_cells_filled_history"] > 0


def test_sampled_grid_values_match_oracle(conn, dataset):
    catalog = dataset["catalog"]
    samples = [(i * 37 + 11) % 1000 for i in range(160)]
    for idx in samples:
        r = catalog[idx]
        sid = r["series_id"]
        with conn.cursor() as cur:
            cur.execute("SELECT value FROM observations_15m WHERE series_id=%s AND ts_utc=%s",
                        (sid, oracle.HORIZON_START + timedelta(hours=idx % 720, minutes=30)))
            v = cur.fetchone()[0]
        assert abs(v - dataset["hourly"][sid][idx % 720]) < 1e-6, "series %s hour %d mismatch" % (sid, idx % 720)


def test_15min_zero_order_hold(conn, dataset):
    catalog = dataset["catalog"]
    for idx in range(3, 1000, 53):
        sid = catalog[idx]["series_id"]
        hour = (idx * 7) % 720
        quarters = hour_quarters(conn, sid, hour)
        assert len(quarters) == 4
        assert max(quarters) - min(quarters) < 1e-12, "series %s hour %d is not held constant" % (sid, hour)
        assert abs(quarters[0] - dataset["hourly"][sid][hour]) < 1e-6


def test_migrate_is_idempotent(conn, migrated, dataset):
    require_ok(migrated, "migrate")
    before = read_json(OUT / "migration_report.json")
    with conn.cursor() as cur:
        cur.execute("SELECT value FROM observations_15m WHERE series_id='s0500' AND ts_utc=%s",
                    (oracle.HORIZON_START + timedelta(hours=10),))
        sample_before = cur.fetchone()[0]
    again = run_cli("migrate")
    require_ok(again, "migrate (second run)")
    after = read_json(OUT / "migration_report.json")
    for key in ("observations_written", "history_rows_written", "series_total", "legacy_rows_read",
                "phantom_rows_dropped", "repeated_rows_reconstructed", "missing_cells_filled_horizon",
                "missing_cells_filled_history", "padding_rows_dropped", "dst_days", "kinds"):
        assert before[key] == after[key], "report field %s changed on rerun" % key
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM observations_15m")
        assert cur.fetchone()[0] == 2880000
        cur.execute("SELECT count(*) FROM history_hourly")
        assert cur.fetchone()[0] == 168000
        cur.execute("SELECT value FROM observations_15m WHERE series_id='s0500' AND ts_utc=%s",
                    (oracle.HORIZON_START + timedelta(hours=10),))
        assert abs(cur.fetchone()[0] - sample_before) < 1e-12


# --------------------------------------------------------------------------- solver
def test_solve_cli_and_report(solved, params):
    require_ok(solved, "solve")
    report = read_json(OUT / "dispatch_report.json")
    assert report["schema_version"] == "1.0"
    assert report["status"] in ("optimal", "feasible")
    assert report["substations"] == 12
    assert report["resources"] == 576 == len(params)
    assert report["schedule_rows"] == 414720
    assert report["schedule_value_count"] == 414720
    assert report["solver"]["name"] == "CBC"
    assert report["solver"]["days_solved"] == 360
    assert report["solver"]["optimal_days"] + report["solver"]["days_solved"] - report["solver"]["optimal_days"] == 360
    assert report["horizon"]["hours"] == 720
    assert report["objective_usd"] > 0
    sha = hashlib.sha256((OUT / "schedule.csv").read_bytes()).hexdigest()
    assert report["schedule_sha256"] == sha
    assert report["solver"]["optimal_days"] >= 1


def test_schedule_shape_and_coverage(sched, params, solved):
    require_ok(solved, "solve")
    assert len(sched) == 576
    expected_ids = {p["resource_id"] for p in params}
    assert set(sched) == expected_ids
    for rid, vals in sched.items():
        assert len(vals) == 720, "resource %s has %d hours" % (rid, len(vals))
        assert all(math.isfinite(v) for v in vals)
    with (OUT / "schedule.csv").open("r", encoding="utf-8", newline="") as fh:
        header = next(csv.reader(fh))
    assert header == ["resource_id", "hour_utc", "p_mw"]


def test_demand_balance(checked):
    assert checked["violations"]["demand_balance"] == 0, checked["examples"]
    assert checked["balance_max_abs_mw"] <= 0.05


def test_thermal_limits_and_min_output(checked):
    assert checked["violations"]["thermal_capacity"] == 0, checked["examples"]
    assert checked["violations"]["thermal_min_output"] == 0, checked["examples"]


def test_renewable_bounds(checked):
    assert checked["violations"]["renewable_bounds"] == 0, checked["examples"]


def test_battery_power_and_soc(checked):
    assert checked["violations"]["battery_power"] == 0, checked["examples"]
    assert checked["violations"]["battery_soc"] == 0, checked["examples"]
    assert checked["violations"]["soc_terminal"] == 0, checked["examples"]


def test_tie_line_limits(checked):
    assert checked["violations"]["tie_limit"] == 0, checked["examples"]


def test_ramp_limits(checked):
    assert checked["violations"]["ramp"] == 0, checked["examples"]


def test_min_up_down_times(checked):
    assert checked["violations"]["min_up_down"] == 0, checked["examples"]


def test_spinning_reserve(checked):
    assert checked["violations"]["reserve"] == 0, checked["examples"]


def test_objective_matches_recomputed_cost(solved, checked):
    require_ok(solved, "solve")
    report = read_json(OUT / "dispatch_report.json")
    diff = abs(report["objective_usd"] - checked["objective_usd"])
    assert diff <= 1.0 + 0.005 * abs(checked["objective_usd"]), "report %s vs recomputed %s" % (
        report["objective_usd"], checked["objective_usd"])
    breakdown = report["objective_breakdown"]
    assert abs(sum(breakdown.values()) - report["objective_usd"]) <= 0.01
    assert abs(sum(d["total_usd"] for d in report["daily_objectives"]) - report["objective_usd"]) <= 0.05


def test_objective_within_oracle_budget(solved, checked):
    require_ok(solved, "solve")
    assert oracle.ORACLE_COST_USD > 0, "oracle cost constant not configured"
    cost = checked["objective_usd"]
    low = 0.5 * oracle.ORACLE_COST_USD
    high = oracle.ORACLE_BUDGET_FACTOR * oracle.ORACLE_COST_USD
    assert low <= cost <= high, "cost %.2f outside [%.2f, %.2f] (oracle %.2f)" % (
        cost, low, high, oracle.ORACLE_COST_USD)


def test_all_constraints_clean(checked):
    assert checked["violations_total"] == 0, checked["violations"]


def test_verify_cli(solved, checked):
    require_ok(solved, "solve")
    result = run_cli("verify")
    require_ok(result, "verify")
    report = read_json(OUT / "verify_report.json")
    assert report["ok"] is True
    assert report["violations_count"] == 0
    assert all(v == 0 for v in report["checks"].values())
    assert report["coverage"]["resources_expected"] == 576
    assert report["coverage"]["resources_present"] == 576
    assert abs(report["objective_usd"] - checked["objective_usd"]) <= 0.01
    assert report["objective_matches_report"] is True
