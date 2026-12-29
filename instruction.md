# GridShift B4 — energy dispatch large-scale migration and upgrade

## Your task

`/app/gridshift` contains **GridShift v1**, the retired hourly dispatch pipeline of a regional
distribution operator. Its exports live in `/app/legacy` and its data model is old: naive local
timestamps, hourly resolution, dropped gaps, missing constraints. The operator is migrating to a
**canonical 15-minute PostgreSQL 16 model** and an **upgraded day-ahead dispatch optimizer**.

Upgrade the package **in place** (inside `/app/gridshift`, keeping it importable as `gridshift` and
keeping the CLI entry point `python -m gridshift {migrate,solve,verify}`). You may add modules inside
the package. Do not edit `/app/legacy` (the input data) and do not write outside `/app/gridshift`,
`/app/out`, `/tmp`. Everything is synthetic: no network access is needed or allowed at run time.

A hidden grading suite runs inside this container. It drives your CLI as a black box, inspects the
PostgreSQL tables directly, and re-checks every schedule constraint with an independent checker.
**Reward is 1 only when every grading test passes; otherwise 0.**

## Runtime contract

Environment variables (already set by the container):

- `GRIDSHIFT_DSN` — PostgreSQL DSN (database `gridshift`, service host `db`, port 5432);
- `GRIDSHIFT_LEGACY_DIR` (default `/app/legacy`) — legacy export tree;
- `GRIDSHIFT_OUT_DIR` (default `/app/out`) — where reports and `schedule.csv` are written.

Every CLI subcommand accepts `--legacy-dir`, `--dsn`, `--out` overriding those defaults:

    python -m gridshift migrate --legacy-dir /app/legacy --dsn "$GRIDSHIFT_DSN" --out /app/out
    python -m gridshift solve   --legacy-dir /app/legacy --dsn "$GRIDSHIFT_DSN" --out /app/out
    python -m gridshift verify  --legacy-dir /app/legacy --dsn "$GRIDSHIFT_DSN" --out /app/out

`migrate` and `solve` exit 0 on success; `verify` exits 0 only when the schedule is feasible.

Pinned dependencies already installed: Python 3.11, `pulp==3.3.2` (bundled CBC solver),
`psycopg[binary]==3.2.3`, `tzdata==2025.1`, `pytest==8.3.4`. The image build regenerates `/app/legacy`
with `python /app/tools/gen_legacy.py --out /app/legacy` (deterministic, 426 files, about 11 MB); run
that command yourself if the directory is ever missing.

## Input: legacy exports (`/app/legacy`)

- `series_catalog.csv` — the 1,000 canonical series: `series_id, kind, substation, source,
  legacy_column, unit, scale`. `source` is `substation` (column lives in `sub-XX/*.csv` and
  `history/sub-XX.csv`) or `system` (columns live in `system.csv` and `history/system.csv`).
  **The canonical value is `legacy_value * scale`** (for example `DEMAND_KW` is kW and becomes MW with
  scale 0.001; `PRICE_CENTS` is USD cents per MWh and becomes USD/MWh with scale 0.01).
- `params/substations.csv` — 12 substations, their IANA timezone (`sub-01`..`sub-06`:
  `Europe/Paris`; `sub-07`..`sub-12`: `America/Santiago`), resource count and peak demand.
- `params/resources.csv` — 576 resources (48 per substation, `resource_index` 1..48): 12 `thermal`,
  16 `wind`, 8 `solar`, 8 `battery`, 4 `tie`. Blank cells mean "not applicable".
- `sub-XX/<YYYY-MM-DD>.csv` — 34 local calendar days (2026-03-18..2026-04-20), 24 labelled rows
  `00:00..23:00` of **naive local wall-clock time** per file, one column per substation series.
  Known legacy defects you must repair:
  - On a **spring-forward** day the skipped hour label still appears (a *phantom* row whose local
    time does not exist); drop it. The remaining labels map to their real UTC instants: the row
    after the gap is one hour later in UTC than its label suggests.
  - On a **fall-back** day the ambiguous hour appears only once (its first occurrence, `fold=0`);
    the second occurrence (`fold=1`) is missing and must be **reconstructed** as a copy of the
    first occurrence's values (zero-order hold) inserted at its real UTC hour.
  - Empty cells are missing values (see the fill rule below).
- `system.csv` — naive **UTC** rows `utc_time` for the 720 horizon hours plus the four system series.
- `history/sub-XX.csv` — the same wide layout for the local days covering the UTC history window
  `2026-03-13T00:00Z .. 2026-03-20T00:00Z` (168 UTC hours). `history/system.csv` is the UTC variant.
  Rows outside the history window are padding and ignored.

### Canonical horizon and history

- Horizon: UTC `2026-03-20T00:00:00Z` (inclusive) to `2026-04-19T00:00:00Z` (exclusive) = **720 hours**
  = **2,880 quarter-hours**. It contains the complete local days `2026-03-29` (Europe/Paris, 23 h)
  and `2026-04-04` (America/Santiago, 25 h).
- History: UTC `2026-03-13T00:00:00Z` .. `2026-03-20T00:00:00Z` = **168 hours**.
- **Fill rule** (applied per series on its ordered UTC-hour sequence, after DST repair): an empty
  hour takes the linear interpolation between the nearest valid hours on both sides (interpolation
  weight is the hour-index distance); if only one side exists, hold that value; if none exists, 0.0.
  Then multiply by the catalog `scale`.
- **15-minute expansion**: zero-order hold — the four quarter-hour steps of an hour
  (`HH:00, HH:15, HH:30, HH:45` UTC) all carry that hour's value.

## Deliverable 1 — `migrate`

Create and fill these tables (idempotent: a second run must leave the same rows and report):

- `series_catalog(series_id text, kind text, substation text, source text, legacy_column text,
  unit text, scale double precision)` — 1,000 rows copied from the legacy catalog;
- `observations_15m(series_id text, ts_utc timestamptz, value double precision)` — **2,880,000 rows**
  (1,000 series × 2,880 steps, contiguous 15-minute steps from `2026-03-20 00:00Z` to
  `2026-04-18 23:45Z`, no NULL/NaN/Infinity values);
- `history_hourly(series_id text, ts_utc timestamptz, value double precision)` — **168,000 rows**
  (1,000 series × 168 hours from `2026-03-13 00:00Z` to `2026-03-19 23:00Z`), filled and scaled with
  the same rules.

Write `<out>/migration_report.json` (UTF-8, JSON object). Required fields, computed from your run:

- `schema_version`: `"1.0"`;
- `horizon`: `{start_utc, end_utc, hours: 720, steps_15m: 2880}`, `history`: `{start_utc, hours: 168}`;
- `series_total`: 1000; `kinds`: mapping kind → series count (15 kinds);
- `legacy_files_read`: number of CSV files read (408 day files + 1 `system.csv` + 12 history
  substation files + 1 `history/system.csv` = 422);
- `legacy_rows_read`: all data rows read from those files including padding rows (12,984);
- `phantom_rows_dropped`, `phantom_cells_dropped`: nonexistent local rows and their cells removed
  from the substation horizon files (a row counts once per row, cells = rows × 83 columns);
- `repeated_rows_reconstructed`, `repeated_cells_reconstructed`: inserted second occurrences of
  ambiguous local hours inside the horizon window;
- `padding_rows_dropped`: real rows of the substation horizon files that fall outside the UTC horizon
  window (history padding is excluded from this counter);
- `duplicate_rows`: rows colliding on the same UTC instant in the horizon (expected 0);
- `missing_cells_filled_horizon`, `missing_cells_filled_history`: empty cells filled by the fill rule
  in the horizon rows (substations + `system.csv`) and history rows;
- `observations_written`: 2880000; `history_rows_written`: 168000;
- `dst_days`: list of `{timezone, local_date, hours}` for local days **fully inside** the horizon
  whose real length is not 24 hours (expected exactly: Europe/Paris `2026-03-29` → 23,
  America/Santiago `2026-04-04` → 25);
- `scaled_kinds`: list of `{kind, scale, series}` for kinds whose catalog scale differs from 1.0.

## Deliverable 2 — `solve`

Decisions are hourly on UTC hour boundaries; **hourly inputs are the arithmetic mean of the four
15-minute canonical values in that hour** (demand, reserve, availability, derates, tie limits).
Solve all 12 substations independently for the 720-hour horizon. Every substation has 48 resources
as listed in `params/resources.csv`; for every substation and hour `t` (0..719):

### Constraints

1. **Demand balance**: `sum over all 48 resources p[r,t] == demand[t]` (MW, hourly mean).
2. **Thermal** (12 per substation, `capacity_mw`, `pmin_ratio`, `ramp_ratio`, `min_up_h`,
   `min_down_h`, `marginal_cost_usd_per_mwh`, `no_load_cost_usd_per_h`, `startup_cost_usd`,
   `initial_online`, `initial_hours`, `initial_output_mw`):
   - effective maximum `pmax[r,t] = capacity_mw * availability[r,t] * (1 - thermal_derate[r,t])`;
   - output is either **off** (`0`) or **on** in `[pmin_ratio * capacity_mw, pmax[r,t]]`;
     commitment state is inferred as on iff `p > 0`;
   - ramp limit: `|p[r,t] - p[r,t-1]| <= ramp_ratio * capacity_mw`, with
     `p[r,-1] = initial_output_mw`;
   - minimum up/down times: `initial_online` (1/0) and `initial_hours` (signed, absolute value =
     consecutive hours already spent in the current state). Whenever the state changes, the new
     state must last at least `min_up_h` hours (when turning on) or `min_down_h` hours (when turning
     off) before the next change; a run still open at the end of hour 719 is not penalised.
3. **Wind / solar** (16 / 8 per substation): `0 <= p[r,t] <= capacity_mw * availability[r,t]`,
   zero cost, curtailment allowed.
4. **Battery** (8 per substation, `capacity_mw` = power rating, `round_trip_efficiency` = eta,
   `soc_min_ratio`, `soc_max_ratio`, `initial_soc_mwh`): energy capacity `E = 4 * capacity_mw` MWh;
   charge/discharge power limit `capacity_mw * availability[r,t] * (1 - battery_derate[r,t])`;
   `p[r,t] > 0` is discharge and `p[r,t] < 0` is charge. Starting from `initial_soc_mwh`:
   `soc[t+1] = soc[t] - p/eta` when `p >= 0`, and `soc[t+1] = soc[t] + (-p)*eta` when `p < 0`;
   require `soc_min_ratio*E <= soc[t+1] <= soc_max_ratio*E` for all hours and
   `soc[720] >= initial_soc_mwh` at the end of the horizon. Zero cost.
5. **Tie lines** (4 per substation; import only), `capacity_mw`, `ramp_ratio`,
   `marginal_cost_usd_per_mwh`, `initial_output_mw`:
   `0 <= p[r,t] <= min(capacity_mw, tie_limit[r,t]) * availability[r,t]` and
   `|p[r,t] - p[r,t-1]| <= ramp_ratio * capacity_mw`, with `p[r,-1] = initial_output_mw`.
   Cost `marginal_cost_usd_per_mwh * p`.
6. **Spinning reserve** (per substation and hour):
   `sum_thermal (pmax[r,t] - p[r,t]) + sum_battery (max(0, pmax_batt[r,t] - max(p[r,t], 0)))
   >= reserve_requirement[t]` (MW).
7. **Objective** (minimise, USD):
   `sum_thermal (marginal_cost*p + no_load_cost*on + startup_cost*start) + sum_tie (marginal_cost*p)`
   where `start` is 1 in the first on-hour after an off-hour (and for an initially offline unit when
   it first turns on).

Tolerances used by the grader: balance 0.05 MW, capacity 0.01 MW, minimum output 0.02 MW,
ramp 0.05 MW, reserve 0.05 MW, SOC 0.02 MWh, tie limit 0.01 MW, cost agreement 0.5% + 1 USD.
The grader also compares the recomputed cost with a reference budget: a feasible schedule whose cost
is at most 101.5% of the reference cost (or cheaper) is accepted.

### Outputs

- `<out>/schedule.csv` — header `resource_id,hour_utc,p_mw`; exactly **414,720 rows** (576 resources
  × 720 hours); `hour_utc` formatted `YYYY-MM-DDTHH:00:00Z` for every UTC hour of the horizon; one
  row per resource and hour.
- `<out>/dispatch_report.json` — required fields: `schema_version: "1.0"`,
  `status` (`"optimal"` or `"feasible"`), `horizon: {start_utc, end_utc, hours: 720, steps_15m: 2880}`,
  `substations: 12`, `resources: 576`, `schedule_file`, `schedule_rows: 414720`,
  `schedule_value_count: 414720`, `schedule_sha256` (SHA-256 of `schedule.csv` bytes),
  `objective_usd`, `objective_breakdown` (`thermal_marginal`, `thermal_noload`, `thermal_startup`,
  `tie`; the four values must sum to `objective_usd`), `solver` (`name: "CBC"`, `engine`,
  `pulp_version`, `decomposition`, `day_hours`, `days_solved: 360`, `optimal_days`, `status_counts`,
  `time_limit_s`, `gap_rel`, `solve_seconds`), `daily_objectives` (12 entries
  `{substation, days: [30 floats], total_usd}`; all `total_usd` sum to `objective_usd`),
  `runtime_seconds`.

An acceptable reference strategy is a per-substation-day linear program solved with PuLP/CBC
(360 small LPs carried across days by ramp, commitment and battery state); any approach that meets
the constraints and the cost budget in reasonable time is accepted.

## Deliverable 3 — `verify`

Read `<out>/schedule.csv` together with the canonical hourly inputs and the static parameters,
recompute all constraints and the objective, and write `<out>/verify_report.json`:

- `schema_version: "1.0"`, `ok` (boolean), `violations_count` (int), `checks` (mapping check name
  → count, covering at least `coverage`, `demand_balance`, `thermal_capacity`, `thermal_min_output`,
  `renewable_bounds`, `battery_power`, `battery_soc`, `soc_terminal`, `tie_limit`, `ramp`,
  `min_up_down`, `reserve`), `coverage: {resources_expected, resources_present, hours}`,
  `balance_max_abs_mw`, `objective_usd`, `objective_breakdown`, `report_objective_usd`,
  `objective_matches_report`.
- Exit 0 iff `ok` is true.

## Verification hints

- The legacy generator is deterministic; the same files are rebuilt in every fresh image.
- You can inspect the database with any PostgreSQL client: `psql "$GRIDSHIFT_DSN"` (psycopg is
  installed). Re-running `migrate` must reset/reload the tables cleanly.
- Watch out for the two timezone transitions and for empty cells next to them; the grader compares
  sampled canonical values, exact table shapes, DST counters, histogram counts and every
  constraint of the schedule.
- Keep the package importable (`python -c "import gridshift"`) and keep `python -m gridshift --help`
  working. Do not add network calls.
