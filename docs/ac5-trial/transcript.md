# AC5 — Independent model trial transcript (artifact summary)

- Task: GridShift B4 — energy dispatch large-scale migration and upgrade (pid 16857)
- Trial workspace: ~trial/16857/~ (ignored by git; a copy of its package is committed at
  ~docs/ac5-trial/attempt/gridshift/~)
- Blind setup: the trial solver received ONLY ~instruction.md~, the legacy baseline package
  ~gridshift/~ (~environment/gridshift~) and the generated legacy exports ~legacy/~. No tests, no oracle,
  no reference solution and no evidence folder were present in the workspace.
- Environment given to the trial: local Python 3.11 with pulp 3.3.2 / psycopg 3.2.3 / tzdata 2025.1,
  and an empty PostgreSQL 16 dev database (synthetic local credentials). Network was not used.
- Solver: independent subagent ~trial-16857~ of this delivery agent. Started 2026-12-29 22:19 CST
  (Asia/Shanghai), final report 2026-12-29 22:54 CST (~39 minutes wall, as reported by the solver).
- Token accounting: not exposed by the harness (recorded as ~null~ in telemetry.json).

## Trial solver final report (verbatim summary)

FILES CHANGED
- gridshift/canonical.py (new): DST repair with ZoneInfo, fill/interp, 15-min expansion helpers, dst_days/scaled_kinds.
- gridshift/migrate.py (new): canonical build + idempotent DROP/CREATE/COPY PostgreSQL load + migration_report.json.
- gridshift/inputs.py (new): DB hourly means loader + static/hours inputs.
- gridshift/dispatch.py (new): per-substation-day PuLP/CBC MILP with carried thermal ramp/commitment/run-length, tie ramp, battery SOC; schedule.csv + dispatch_report.json.
- gridshift/verify.py (new): independent constraint/objective re-check + verify_report.json.
- gridshift/__main__.py, gridshift/__init__.py updated. legacy_naive.py/common.py left in place.

FINAL COMMANDS / REAL EXIT CODES (run from TRIAL_DIR with PYTHONPATH=TRIAL_DIR)
- python -m gridshift migrate --legacy-dir legacy --dsn <dev DSN> --out out  => exit 0 (20.7s)
- python -m gridshift solve   --legacy-dir legacy --dsn <dev DSN> --out out  => exit 0 (successful run: 107.3s wall)
- python -m gridshift verify  --legacy-dir legacy --dsn <dev DSN> --out out  => exit 0 (final run 42.4s)
- python -c "import gridshift" => ok; python -m gridshift --help => ok.

MEASURED MIGRATION
series_catalog 1000; observations_15m 2,880,000; history_hourly 168,000; 2880 distinct 15m instants/1000 series, 720 hours; no NULL/NaN/Inf.
report: legacy_files_read 422, legacy_rows_read 12696 (instruction text at trial time), phantom_rows/cells 6/498, repeated_rows/cells 6/498, padding_rows_dropped 1152, duplicate_rows 0, missing_cells_filled_horizon 7854, missing_cells_filled_history 2374; dst_days Paris 2026-03-29=23h and Santiago 2026-04-04=25h; scaled_kinds demand 0.001 x12, system_price 0.01 x1.

MEASURED SOLVE
schedule.csv rows 414,720 (576x720), 18,344,529 bytes, sha256 matches report.
objective_usd 50,281,180.560334176; breakdown: thermal_marginal 43,635,356.60136504, thermal_noload 2,050,043.3900000092, thermal_startup 115,208.23, tie 4,480,572.338969135 (sum equals objective); 12 daily_objectives entries x 30 days, daily totals sum 50,281,180.56.
status optimal, 360/360 days Optimal, time_limit_s 2.5, gap_rel 0.002, runtime_seconds 107.3.

VERIFY (final): ok=True, violations_count=0, coverage 576 expected/576 present/720 hours, balance_max_abs_mw 5.0e-6, objective_matches_report=True, all 12 checks zero.

UNCERTAINTIES/GAPS (as reported by the solver)
- solver.solve_seconds in the final report (954.46) is the sum of per-worker solve seconds from a run before a small tweak; code now reports wall-clock solve_seconds.
- legacy_rows_read 12696 came from the instruction text; the raw count of the 422 files is 12984 (288 history padding rows).
- Solve is feasible per-day MILP at 0.2% gap; exact cost vs hidden reference unknown to the solver.
- Migration ~21-30s, solve ~107s on the 32-core authoring host (12 workers); fewer cores are slower.

## Auditor note

The trial ran against instruction v1, which stated ~legacy_rows_read = 12,696~ (stale after the history
export was extended to eight local days per zone). The current instruction and the oracle use the
measured raw count 12,984. The trial's own numbers show every structural quantity was correct; only
that single counter follows the stale instruction text. The grading log in this folder records the real
outcome, including whichever tests failed. The trial's cost (50.28 M USD) is well below the reference
cost (69.81 M USD) because it used a full MILP commitment while the reference uses a rule-based
commitment; the grader accepts any feasible cost at or below 101.5% of the reference.
