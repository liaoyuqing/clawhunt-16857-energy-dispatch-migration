# Milestones, dependency graph and checkpoints (AC4)

Task: GridShift B4 — energy dispatch large-scale migration and upgrade (pid 16857). Horizon: 72 hours
(H0–H72), six milestones M0–M5, 24 sub-tasks. The milestone clock is anchored to the order hand-in
window (`2026-12-29T04:06:14+08:00`, ending at the 2027-01-01T04:06:14+08:00 assignment deadline);
`docs/timeline.jsonl` fixes the anchor and records planned windows, wait durations and token budgets,
plus the authoring session's actual evidence runs.

## M0 — Recon and data-contract design (H0–H6)

- Read `REQUIREMENT.md`, the bid report and the 6 acceptance criteria.
- Design the 1,000-series catalogue (576 resource availability + 424 auxiliary) and the 83-column substation layout.
- Fix the UTC horizon `2026-03-20T00:00Z .. 2026-04-19T00:00Z` containing the Paris and Santiago DST transitions.
- Draft `instruction.md` and the baseline package.

Checkpoint M0: `gen_legacy.py` emits 426 files / 12,984 rows / 1,007,520 cells; `docs/check_trace.py` is ok=true.

## M1 — Deterministic legacy exports and container (H6–H18)

- Synthesise 576 resources (288 thermal, 192 wind, 96 solar, 96 battery, 48 tie) with smooth deterministic formulas.
- Seed 11,447 empty cells (max two consecutive per series), the spring phantom rows and the fall-back missing hour.
- Pin `pulp==3.3.2` (CBC), `psycopg[binary]==3.2.3`, `tzdata==2025.1`, `pytest==8.3.4`; Dockerfile rebuilds the data at build time.
- `docker compose build app` and run `gen_legacy.py` inside the image.

Checkpoint M1: image builds; `/app/legacy` has 426 files; `expected_observations_15m = 2,880,000`.

## M2 — Migration layer (H18–H30)

- Map naive local labels through `ZoneInfo` to UTC; drop the 6 nonexistent local hours (498 cells).
- Reconstruct the 6 missing second occurrences of ambiguous hours (498 cells) with zero-order hold.
- Apply catalog scales (`DEMAND_KW` 0.001, `PRICE_CENTS` 0.01), interpolate missing cells on the UTC hour axis, hold edges.
- Expand hourly values to 2,880 quarter-hours (ZOH) and `COPY` 2,880,000 rows + 168,000 history rows into PostgreSQL 16.
- Write `migration_report.json` and make the load idempotent.

Checkpoint M2: `observations_15m` = 2,880,000 rows (1,000 × 2,880); `history_hourly` = 168,000 rows; DST counters 6 / 6; `dst_days` = Paris 2026-03-29 (23 h), Santiago 2026-04-04 (25 h).

## M3 — Upgraded dispatch optimizer and verify (H30–H46)

- Aggregate 15-minute data to hourly means; read the 576 static resource parameters.
- Solve 12 substations × 30 UTC days = 360 linear programs with PuLP/CBC (carried ramp, commitment and battery SOC state).
- Enforce demand balance, thermal capacity/derate/min-output/ramp/min up-down, wind & solar limits, battery power/SOC/terminal SOC, tie import limits and ramps, spinning reserve; minimise marginal + no-load + startup + tie cost.
- `verify` re-checks 12 check families and writes `verify_report.json`.

Checkpoint M3: `schedule.csv` = 414,720 rows; `verify_report.ok = true` with 0 violations; objective from the measured run (see docs/REPRODUCE.md).

## M4 — Hidden grading suite and oracle (H46–H58)

- Independent `tests/oracle.py` re-implements the documented migration rules and constraint checks.
- 28 black-box pytest checks: table shapes, DST, scaling, fill, sampling, schedule shape, every constraint family, cost agreement and budget, verify CLI.
- Reference run = 28 passed / reward 1; baseline (legacy v1) run = reward 0.

Checkpoint M4: reference log shows `28 passed` and `reward=1`; baseline log shows `reward=0`.

## M5 — Mutation testing, model trial, audit, evidence freeze (H58–H72)

- 14 single-point non-equivalent mutants across legacy.py / db.py / optimizer.py / migrate.py, full suite re-run in the container; `docs/ac3-mutation.jsonl` + `docs/mutation-report.md`.
- One independent blind model trial (baseline + instruction only), graded with the same suite; patch/transcript/grading log/telemetry under `docs/ac5-trial/`.
- `docs/audit_trial.py` anti-cheat audit; `docs/ac5-audit.txt`.
- Licenses/sources (`SOURCES.csv`, `licenses/`, `docs/AI_AUTHORIZATION.md`), anonymous repository check, `REVIEW.md` handoff.

Checkpoint M5: mutation score 14/14 killed; audit verdict PASS; `check_trace.py` ok=true; anonymous repo check HTTP 200.

## Sub-task dependency graph

See `dependency.mmd` (Mermaid source) and `dependency.svg` (rendered). Edges: M0 → M1 → M2 → M3 → M4 → M5,
with M1 → M4 (the grader needs the generated dataset) and M2 → M4 (migration tests need the migration tables).

Machine-readable checkpoints, windows, token budgets and wait durations: `checkpoints.json` and `timeline.jsonl`.
