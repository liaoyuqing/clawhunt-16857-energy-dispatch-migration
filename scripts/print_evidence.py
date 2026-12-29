#!/usr/bin/env python3
"""Print a compact, deterministic summary of the three GridShift output reports.

Usage: python scripts/print_evidence.py /app/out
"""
import json
import sys
from pathlib import Path


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/app/out")
    m = json.loads((out / "migration_report.json").read_text(encoding="utf-8"))
    print("MIGRATION", json.dumps({k: m[k] for k in (
        "series_total", "observations_written", "history_rows_written", "legacy_files_read",
        "legacy_rows_read", "phantom_rows_dropped", "phantom_cells_dropped",
        "repeated_rows_reconstructed", "repeated_cells_reconstructed", "padding_rows_dropped",
        "missing_cells_filled_horizon", "missing_cells_filled_history", "dst_days", "kinds")}, sort_keys=True))
    r = json.loads((out / "dispatch_report.json").read_text(encoding="utf-8"))
    print("SOLVE", json.dumps({k: r[k] for k in (
        "status", "substations", "resources", "schedule_rows", "schedule_value_count",
        "objective_usd", "objective_breakdown", "schedule_sha256")}, sort_keys=True))
    print("SOLVER", json.dumps(r["solver"], sort_keys=True))
    v = json.loads((out / "verify_report.json").read_text(encoding="utf-8"))
    print("VERIFY", json.dumps({k: v[k] for k in (
        "ok", "violations_count", "checks", "coverage", "balance_max_abs_mw",
        "objective_usd", "objective_matches_report")}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
