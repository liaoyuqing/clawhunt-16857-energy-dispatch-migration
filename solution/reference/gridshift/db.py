"""PostgreSQL helpers: schema, COPY loading, hourly aggregation."""
from datetime import datetime, timedelta

import psycopg

from .config import HORIZON_HOURS, HORIZON_START, HISTORY_HOURS, HISTORY_START, STEPS_15M, STEPS_PER_HOUR, UTC

DDL = [
    "DROP TABLE IF EXISTS observations_15m",
    "DROP TABLE IF EXISTS history_hourly",
    "DROP TABLE IF EXISTS series_catalog",
    "DROP TABLE IF EXISTS migration_meta",
    """CREATE TABLE series_catalog (
        series_id text PRIMARY KEY,
        kind text NOT NULL,
        substation text NOT NULL,
        source text NOT NULL,
        legacy_column text NOT NULL,
        unit text NOT NULL,
        scale double precision NOT NULL
    )""",
    """CREATE TABLE observations_15m (
        series_id text NOT NULL,
        ts_utc timestamptz NOT NULL,
        value double precision NOT NULL
    )""",
    """CREATE TABLE history_hourly (
        series_id text NOT NULL,
        ts_utc timestamptz NOT NULL,
        value double precision NOT NULL
    )""",
    "CREATE TABLE migration_meta (key text PRIMARY KEY, value text NOT NULL)",
]


def connect(dsn):
    return psycopg.connect(dsn)


def reset_schema(conn):
    with conn.cursor() as cur:
        for stmt in DDL:
            cur.execute(stmt)
    conn.commit()


def load_catalog(conn, catalog):
    with conn.cursor() as cur:
        with cur.copy("COPY series_catalog (series_id, kind, substation, source, legacy_column, unit, scale) FROM STDIN") as cp:
            for r in catalog:
                cp.write_row((r["series_id"], r["kind"], r["substation"], r["source"],
                              r["legacy_column"], r["unit"], float(r["scale"])))
    conn.commit()


def _iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def load_observations(conn, catalog, obs):
    hour_starts = [HORIZON_START + timedelta(hours=h) for h in range(HORIZON_HOURS)]
    with conn.cursor() as cur:
        with cur.copy("COPY observations_15m (series_id, ts_utc, value) FROM STDIN") as cp:
            buf = []
            for r in catalog:
                sid = r["series_id"]
                vals = obs[sid]
                for h in range(HORIZON_HOURS):
                    base = hour_starts[h]
                    v = vals[h * STEPS_PER_HOUR]
                    for k in range(STEPS_PER_HOUR):
                        buf.append("%s\t%s\t%r\n" % (sid, _iso(base + timedelta(minutes=15 * k)), v))
                    if len(buf) >= 48000:
                        cp.write("".join(buf))
                        buf = []
            if buf:
                cp.write("".join(buf))
        cur.execute("CREATE INDEX observations_15m_series_ts_idx ON observations_15m (series_id, ts_utc)")
        cur.execute("ANALYZE observations_15m")
    conn.commit()


def load_history(conn, catalog, history):
    hour_starts = [HISTORY_START + timedelta(hours=h) for h in range(HISTORY_HOURS)]
    with conn.cursor() as cur:
        with cur.copy("COPY history_hourly (series_id, ts_utc, value) FROM STDIN") as cp:
            buf = []
            for r in catalog:
                sid = r["series_id"]
                vals = history[sid]
                for h in range(HISTORY_HOURS):
                    buf.append("%s\t%s\t%r\n" % (sid, _iso(hour_starts[h]), vals[h]))
                if len(buf) >= 24000:
                    cp.write("".join(buf))
                    buf = []
            if buf:
                cp.write("".join(buf))
        cur.execute("CREATE INDEX history_hourly_series_ts_idx ON history_hourly (series_id, ts_utc)")
    conn.commit()


def fetch_hourly(conn, series_ids):
    """Mean of the four 15-minute steps for every (series, UTC hour)."""
    ids = list(series_ids)
    out = {sid: [0.0] * HORIZON_HOURS for sid in ids}
    start_naive = HORIZON_START.replace(tzinfo=None)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT series_id, date_trunc('hour', ts_utc AT TIME ZONE 'UTC') AS h, avg(value) "
            "FROM observations_15m WHERE series_id = ANY(%s) GROUP BY 1, 2 ORDER BY 1, 2",
            (ids,),
        )
        for sid, h, v in cur:
            idx = int((h - start_naive).total_seconds() // 3600)
            if 0 <= idx < HORIZON_HOURS:
                out[sid][idx] = float(v)
    return out
