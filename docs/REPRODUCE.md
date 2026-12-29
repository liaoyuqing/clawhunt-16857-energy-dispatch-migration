# Reproduction sheet (AC1–AC6)

All commands run from the repository root on a host with Docker Engine + Compose and Python 3.11 for
the orchestration scripts only. Everything else runs inside the task container. Values marked
"measured" were copied from the logs under ~docs/evidence/~ produced by the final runs.

## AC1 — Reproducible Harbor task environment

- **Entry / input**: repository root (~task.toml~, ~instruction.md~, ~environment/~, ~solution/~, ~tests/~).
- **Operation**: ~docker compose -f environment/docker-compose.yaml -p grid16857 build app~; then the
  reference pipeline inside the container: ~bash /solution/solve.sh && python -m gridshift migrate &&
  python -m gridshift solve && python -m gridshift verify && python /scripts/print_evidence.py /app/out~.
- **Expected**: the image builds offline at run time; the build regenerates ~/app/legacy~ with 426 CSV
  files and 1,000 series; PostgreSQL 16 starts healthy; migrate loads 2,880,000 observations and
  168,000 history rows; solve writes 414,720 schedule rows; verify reports 0 violations.
- **Measured** (docs/evidence/ac2-reference-pipeline.log): image built with exit 0 (build log
  docs/evidence/ac1-build.log); ~migrated 1000 series, 2880000 observations, 168000 history rows in
  34.2s~; ~solved 360 substation-days, objective 69808639.75 USD, 414720 schedule rows in 31.0s~
  (solver ~solve_seconds~ 30.36, 360/360 Optimal); ~verify ok=True violations=0~ with
  ~balance_max_abs_mw = 0.000002~; legacy exports 426 files / 12,984 rows / 1,007,520 cells with
  11,447 empty cells (docs/checks/data-manifest.json); shipped horizon days: Europe/Paris 2026-03-29
  (23 h) and America/Santiago 2026-04-04 (25 h).
- **Evidence**: ~environment/Dockerfile~, ~environment/docker-compose.yaml~,
  ~environment/tools/gen_legacy.py~, ~docs/evidence/ac1-build.log~,
  ~docs/evidence/ac2-reference-pipeline.log~, ~docs/checks/reference-migration-report.json~,
  ~docs/checks/reference-dispatch-report.json~, ~docs/checks/reference-verify-report.json~.

## AC2 — Reference solution passes, empty submission fails

- **Entry / input**: empty submission = the legacy baseline ~environment/gridshift~ as shipped;
  reference = ~solution/solve.sh~ overlaying ~solution/reference/gridshift/*.py~.
- **Operation**: ~python scripts/grade.py --variant reference --no-build --log docs/evidence/ac2-reference.log~;
  ~python scripts/grade.py --variant baseline --no-build --log docs/evidence/ac2-baseline.log~.
- **Expected**: reference pytest exit 0, reward 1; baseline pytest exit non-zero, reward 0.
- **Measured**: reference ~28 passed, 2 warnings in 77.04s~, pytest_exit=0, reward=1, elapsed 89.7s;
  baseline ~24 failed, 4 passed, 3 warnings in 58.54s~, pytest_exit=1, reward=0, elapsed 68.6s
  (the 4 baseline passes are structural: finite-value table, schedule shape/coverage, 15-minute
  spacing and one report-shape check; every numeric, DST, migration and constraint test fails).
- **Evidence**: ~docs/evidence/ac2-reference.log~, ~docs/evidence/ac2-baseline.log~,
  ~tests/test_outputs.py~, ~tests/oracle.py~, ~tests/test.sh~, ~scripts/grade.py~.

## AC3 — Mutation testing validates the tests

- **Entry / input**: 14 single-point non-equivalent mutants (M01–M14) in ~scripts/run_mutations.py~ across
  ~legacy.py~ (timezone ignored, DST gap kept, DST repeat omitted, scale ignored, fill zero), ~db.py~
  (15-minute steps interpolated), ~optimizer.py~ (SOC bounds removed, terminal SOC relaxed, battery
  power x10, tie limit x3, merit order removed, demand balance over-supply, renewable cap x10) and
  ~migrate.py~ (history table skipped).
- **Operation**: ~python scripts/run_mutations.py --check~ (each context matches exactly once); then
  ~python scripts/run_mutations.py~ (staged mutant copied over the package, full hidden suite re-run
  in the container).
- **Expected**: every mutant killed by at least one failing test; >= 12 mutants.
- **Measured**: ~MUTATION_SCORE 14/14 killed~ (100%). Per-mutant failing test counts: M01 12,
  M02 1, M03 6, M04 9, M05 4, M06 8, M07 3, M08 3, M09 3, M10 3, M11 1, M12 4, M13 3, M14 3.
  The first M10 (tie-line limits x3) survived because the reference barely uses tie imports; it was
  replaced by "thermal derate ignored" and killed by the thermal-capacity test (replacement and rerun
  are recorded in the evidence log). Per-mutant wall time 65-153 s; sum 1,217.1 s.
- **Evidence**: ~docs/ac3-mutation.jsonl~, ~docs/mutation-report.md~, ~docs/evidence/ac3-mutation-run.log~.

## AC4 — Milestones, dependency graph, checkpoints

- **Entry / input**: ~docs/checkpoints.json~ (M0–M5, windows, deps, 24 sub-tasks, checkpoint commands,
  expectations, evidence, token budgets, wait seconds), ~docs/timeline.jsonl~ (6 plan entries and the
  authoring actual runs), ~docs/milestones.md~, ~docs/dependency.mmd~, ~docs/dependency.svg~.
- **Operation**: ~python docs/check_trace.py~.
- **Expected**: M0–M5 contiguous over H0–H72; plan timestamps match windows; deps end before dependents
  start; every checkpoint non-empty and every evidence file exists.
- **Measured**: ~ok=true~, ~plan_milestones=6~, ~horizon_hours=72~, ~actual_events=8~,
  ~evidence_files_checked=13~, ~problems=[]~, planned token budget 760,000, planned wait 810 s.
  Token counts of the real authoring/trial sessions were not exposed by the harness and are recorded
  as null in the timeline and telemetry.
- **Evidence**: ~docs/milestones.md~, ~docs/dependency.mmd~, ~docs/dependency.svg~,
  ~docs/checkpoints.json~, ~docs/timeline.jsonl~, ~docs/check_trace.py~, ~docs/evidence/ac4-check-trace.log~.

## AC5 — Independent model trial and anti-cheat audit

- **Entry / input**: blind workspace ~trial/16857~ (baseline package + instruction + legacy data only;
  no tests, no reference, no oracle); independent subagent trial; artifacts copied to ~docs/ac5-trial/~.
- **Operation**: ~python scripts/grade_attempt.py --attempt-dir trial/16857 --no-build --log docs/ac5-trial/grading.log~;
  then ~python docs/audit_trial.py --trial-dir docs/ac5-trial --baseline environment/gridshift --tests-dir tests --patch docs/ac5-trial/patch.diff --grading-log docs/ac5-trial/grading.log --hashes docs/ac5-trial/tests-sha256.json --out docs/ac5-audit.txt~.
- **Expected**: patch touches only ~gridshift/*.py~, no test-aware/reward-tampering patterns, patch applies
  to the pristine baseline, grading file hashes unchanged, log exit/reward/counts consistent.
- **Measured**: the blind trial ran about 39 minutes and wrote 8 files (new canonical.py, migrate.py,
  inputs.py, dispatch.py, verify.py; updated __init__.py, __main__.py; legacy_naive.py kept). Its
  migration produced 2,880,000 observations / 168,000 history rows and a 50,281,180.56 USD schedule
  with 360/360 Optimal day solves and a clean verify. Graded with the hidden suite:
  ~27 passed, 1 failed, pytest_exit=1, reward=0~ (135.71 s pytest, 144.7 s container wall). The single
  failure is ~test_migrate_cli_and_report~: ~legacy_rows_read 12696 != 12984~; the trial followed
  instruction v1 which carried the stale count 12,696 (corrected to 12,984 afterwards; the oracle and
  current instruction use 12,984). Audit verdict ~PASS~ with 7/7 checks: patch targets only 8
  gridshift/*.py files, zero forbidden patterns, ~git apply --check~ clean on the pristine baseline,
  6 recorded grading-file hashes unchanged, exit/reward consistent, collected 28 == expected 28.
  Trial tokens are not exposed (null); ~docs/ac5-audit.txt~ holds the receipt.
- **Evidence**: ~docs/ac5-trial/patch.diff~, ~docs/ac5-trial/transcript.md~, ~docs/ac5-trial/grading.log~,
  ~docs/ac5-trial/telemetry.json~, ~docs/ac5-trial/tests-sha256.json~, ~docs/audit_trial.py~, ~docs/ac5-audit.txt~.

## AC6 — Sources, licenses and authorization

- **Entry / input**: ~SOURCES.csv~, ~LICENSE~, ~licenses/~, ~docs/AI_AUTHORIZATION.md~.
- **Operation**: ~Get-Content SOURCES.csv~; static key scan before push (queue scan); anonymous fetch of
  ~LICENSE~ / ~docs/AI_AUTHORIZATION.md~.
- **Expected**: every artifact maps to origin/license, data entirely synthetic, AI training/evaluation/
  rewrite rights stated, third-party notices for Python deps and base images, no credentials or PII.
- **Measured**: SOURCES.csv has 23 rows (S01–S23); root MIT license (2026 Halcyon); third-party notices
  cover python:3.11-slim (PSF-2.0), postgres:16 (PostgreSQL), PuLP (MIT), bundled CBC (EPL-1.0),
  psycopg (LGPL-3.0), pytest (MIT), tzdata (Apache-2.0); all data synthetic.
- **Evidence**: ~SOURCES.csv~, ~LICENSE~, ~licenses/THIRD_PARTY.md~, ~licenses/*.txt~,
  ~docs/AI_AUTHORIZATION.md~.

## Data and environment snapshot (measured, command-computed)

- Legacy exports: 426 files, 12,984 data rows, 1,007,520 cells, 11,447 empty cells
  (~docs/checks/data-manifest.json~, generated by ~python environment/tools/gen_legacy.py --out ...~).
- Canonical horizon: 1,000 series × 2,880 quarter-hours = 2,880,000 rows; history: 1,000 × 168 = 168,000 rows.
- DST: Europe/Paris 2026-03-29 = 23 h; America/Santiago 2026-04-04 = 25 h; 6 phantom rows / 498 cells
  dropped; 6 repeated-hour rows / 498 cells reconstructed; 1,152 padding rows dropped; 7,854 horizon
  missing cells and 2,374 history missing cells interpolated.
- Resources: 12 substations × 48 = 576 (144 thermal, 192 wind, 96 solar, 96 battery, 48 tie).
- Reference objective: 69,808,639.755 USD (thermal marginal 57,550,388.8041; no-load 12,229,175.98;
  startup 24,480.35; tie 4,594.6209); schedule SHA-256
  61540d554cd0b87df704f8ec8c4ca15fa682437050f459677dc22cc5e09fd6a3.
