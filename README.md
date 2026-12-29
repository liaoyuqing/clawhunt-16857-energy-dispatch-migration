# GridShift B4 — energy dispatch large-scale migration and upgrade (Harbor task)

A self-contained Harbor-style task package (pid 16857): legacy hourly exports of a synthetic
12-substation energy system must be migrated to a canonical 15-minute PostgreSQL 16 model and
solved by an upgraded 30-day dispatch optimizer. Everything is synthetic and reproducible offline.

| Piece | Where |
| --- | --- |
| Task statement (what the solver sees) | `instruction.md` |
| Task metadata | `task.toml` |
| Legacy baseline package + image | `environment/` (`gridshift/`, `tools/gen_legacy.py`, `Dockerfile`, `docker-compose.yaml`) |
| Reference solution | `solution/reference/gridshift/` + `solution/solve.sh` |
| Hidden grading suite (28 tests) | `tests/test_outputs.py`, `tests/oracle.py`, `tests/test.sh` |
| Mutation testing (14 mutants) | `scripts/run_mutations.py`, `docs/mutation-report.md`, `docs/ac3-mutation.jsonl` |
| Milestones / dependency graph / checkpoints | `docs/milestones.md`, `docs/dependency.mmd`, `docs/dependency.svg`, `docs/checkpoints.json`, `docs/timeline.jsonl`, `docs/check_trace.py` |
| Model trial + anti-cheat audit | `docs/ac5-trial/`, `docs/audit_trial.py`, `docs/ac5-audit.txt` |
| Sources, licenses, authorization | `SOURCES.csv`, `LICENSE`, `licenses/`, `docs/AI_AUTHORIZATION.md` |
| Reproduction sheet | `docs/REPRODUCE.md` |
| Evidence logs | `docs/evidence/` |

## What the solver has to do

1. `python -m gridshift migrate`: repair the legacy exports (Europe/Paris and America/Santiago IANA
   zones, spring-forward phantom rows, fall-back repeated hour reconstruction, unit scales, linear
   gap filling, zero-order-hold 15-minute expansion) and load 1,000 series × 2,880 steps =
   **2,880,000 observations** plus **168,000 history rows** into PostgreSQL 16; write
   `migration_report.json`.
2. `python -m gridshift solve`: solve the 12-substation × 720-hour dispatch problem with demand
   balance, thermal capacity/derate/min-output/ramp/min up-down, wind & solar availability, battery
   power and SOC dynamics, tie-line import limits and ramps, spinning reserve, and a mixed
   no-load/startup/marginal cost objective. Write `schedule.csv` (414,720 rows) and
   `dispatch_report.json`.
3. `python -m gridshift verify`: independently re-check the schedule and exit 0 only when feasible.

The baseline `environment/gridshift` is the naive v1 pipeline (UTC-naive timestamps, no fill, no
scales, hourly only, split-demand dispatch); it runs but fails the grading suite (reward 0). The
reference solution replaces the package and scores reward 1.

## Quick start (host with Docker Engine + Compose and Python 3.11)

`python` here only runs the orchestration scripts; all code runs inside the task container.

    docker compose -f environment/docker-compose.yaml -p grid16857 build app
    python scripts/grade.py --variant reference --no-build --log docs/evidence/ac2-reference.log
    python scripts/grade.py --variant baseline  --no-build --log docs/evidence/ac2-baseline.log

The reference run applies `solution/solve.sh` inside the container and then runs the hidden suite
(`tests/test_outputs.py`). The suite itself drives the CLI (`migrate`, `solve`, `verify`); pytest
exit 0 maps to reward 1. Run times on the authoring host: see the logs (migrate about one minute,
solve about one minute, suite about two minutes in total).

Useful commands:

    python scripts/run_mutations.py --check        # validate all 14 mutant contexts (no Docker needed)
    python scripts/run_mutations.py                # stage mutants, re-run the full suite in the container
    python docs/check_trace.py                     # validate milestones, windows, checkpoints
    python docs/audit_trial.py --trial-dir docs/ac5-trial ...   # see docs/REPRODUCE.md for the full call

## Environment details

- `environment/Dockerfile`: `python:3.11-slim` + pinned `requirements.txt`; generates the 426 legacy
  CSV files (about 11 MB) at build time with `python tools/gen_legacy.py --out /app/legacy`.
- `environment/docker-compose.yaml`: `db` (`postgres:16`, synthetic dev credentials only) and `app`.
- Runtime variables: `GRIDSHIFT_DSN`, `GRIDSHIFT_LEGACY_DIR`, `GRIDSHIFT_OUT_DIR`.
- Legacy data volume: 1,000 series × 2,880 quarter-hours = 2,880,000 observations; history 1,000 ×
  168 = 168,000 rows; legacy exports 426 files / 12,984 rows / 1,007,520 cells (11,447 empty).
- Local DST days in the horizon: 2026-03-29 Europe/Paris (23 h), 2026-04-04 America/Santiago (25 h).

## Notes

- All input data is generated from deterministic synthetic formulas (no real grid, market or
  customer data). Licenses and provenance are listed in `SOURCES.csv` and `licenses/`; the task is
  released under MIT and may be used for AI training, fine-tuning and evaluation (see
  `docs/AI_AUTHORIZATION.md`).
- The legacy exports are never committed: they are rebuilt deterministically inside the image.
- The grading suite is self-contained; it imports only the oracle in `tests/oracle.py` and never
  imports candidate modules other than through the documented CLI.
