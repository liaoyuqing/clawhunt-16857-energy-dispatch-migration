#!/usr/bin/env python3
"""Mutation testing for the GridShift B4 task (AC3).

Each mutant is one non-equivalent source change applied to the reference
implementation.  The full hidden grading suite is re-run inside the task
container; every mutant must be killed (at least one test fails).
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPOSE_FILE = REPO / "environment" / "docker-compose.yaml"
PROJECT = "grid16857"
REFERENCE = REPO / "solution" / "reference" / "gridshift"
TESTS = REPO / "tests"
STAGING = REPO / ".mutants"
JSONL = REPO / "docs" / "ac3-mutation.jsonl"
REPORT = REPO / "docs" / "mutation-report.md"

MUTANTS = [
    {"id": "M01", "file": "legacy.py", "operator": "timezone-ignored",
     "description": "substation timestamps are interpreted as UTC instead of the IANA zone",
     "old": '    zone = ZoneInfo(ZONES[sub])\n    hour_values = {}  # utc datetime -> {col: float|None}',
     "new": '    zone = ZoneInfo("UTC")\n    hour_values = {}  # utc datetime -> {col: float|None}'},
    {"id": "M02", "file": "legacy.py", "operator": "dst-gap-kept",
     "description": "the nonexistent spring-forward local hour is stored at naive UTC instead of dropped",
     "old": '                if back != local:\n                    counts["phantom_rows_dropped"] += 1\n                    counts["phantom_cells_dropped"] += len(cols)\n                    continue',
     "new": '                if back != local:\n                    utc0 = local.replace(tzinfo=UTC)'},
    {"id": "M03", "file": "legacy.py", "operator": "dst-repeat-omitted",
     "description": "the missing second occurrence of the fall-back hour is not reconstructed",
     "old": '                if utc1 != utc0 and utc1.astimezone(zone).replace(tzinfo=None) == local:',
     "new": '                if utc1 != utc0 and utc1.astimezone(zone).replace(tzinfo=None) == local and False:'},
    {"id": "M04", "file": "legacy.py", "operator": "scale-ignored",
     "description": "catalog unit scales are forced to 1.0 (kW/cents not converted)",
     "old": '            r["scale"] = float(r["scale"])',
     "new": '            r["scale"] = 1.0'},
    {"id": "M05", "file": "legacy.py", "operator": "fill-zero",
     "description": "missing hourly values are filled with 0.0 instead of linear interpolation",
     "old": '            out[i] = v0 + (v1 - v0) * (i - left) / float(right - left)',
     "new": '            out[i] = 0.0'},
    {"id": "M06", "file": "db.py", "operator": "expansion-interpolated",
     "description": "15-minute steps add a ramp instead of holding the hourly value",
     "old": '                        buf.append("%s\\t%s\\t%r\\n" % (sid, _iso(base + timedelta(minutes=15 * k)), v))',
     "new": '                        buf.append("%s\\t%s\\t%r\\n" % (sid, _iso(base + timedelta(minutes=15 * k)), v + 0.001 * k))'},
    {"id": "M07", "file": "optimizer.py", "operator": "soc-bounds-removed",
     "description": "battery SOC lower/upper bounds are removed from the LP",
     "old": '            soc = [pulp.LpVariable(_vname(rid, "soc", t), lowBound=soc_min, upBound=soc_max) for t in range(T)]',
     "new": '            soc = [pulp.LpVariable(_vname(rid, "soc", t)) for t in range(T)]'},
    {"id": "M08", "file": "optimizer.py", "operator": "terminal-soc-relaxed",
     "description": "end-of-horizon battery SOC is no longer required to return to its initial level",
     "old": '                prob += soc[T - 1] >= r["initial_soc_mwh"]',
     "new": '                prob += soc[T - 1] >= 0.0'},
    {"id": "M09", "file": "optimizer.py", "operator": "battery-power-relaxed",
     "description": "battery charge/discharge power limits are multiplied by ten",
     "old": '            ch = [pulp.LpVariable(_vname(rid, "ch", t), lowBound=0, upBound=cap * avail[rid][h0 + t] * (1.0 - derate[rid][h0 + t])) for t in range(T)]\n            dis = [pulp.LpVariable(_vname(rid, "dis", t), lowBound=0, upBound=cap * avail[rid][h0 + t] * (1.0 - derate[rid][h0 + t])) for t in range(T)]',
     "new": '            ch = [pulp.LpVariable(_vname(rid, "ch", t), lowBound=0, upBound=10.0 * cap * avail[rid][h0 + t] * (1.0 - derate[rid][h0 + t])) for t in range(T)]\n            dis = [pulp.LpVariable(_vname(rid, "dis", t), lowBound=0, upBound=10.0 * cap * avail[rid][h0 + t] * (1.0 - derate[rid][h0 + t])) for t in range(T)]'},
    {"id": "M10", "file": "optimizer.py", "operator": "thermal-derate-ignored",
     "description": "thermal derate is ignored in the effective maximum output",
     "old": '            pmax = [cap * avail[rid][h0 + t] * (1.0 - derate[rid][h0 + t]) for t in range(T)]',
     "new": '            pmax = [cap * avail[rid][h0 + t] for t in range(T)]'},
    {"id": "M11", "file": "optimizer.py", "operator": "merit-order-removed",
     "description": "thermal marginal cost is zeroed in the objective (merit order ignored)",
     "old": '                    terms.append(mc * p[t])\n                    const_cost += nl',
     "new": '                    terms.append(0.0 * mc * p[t])\n                    const_cost += nl'},
    {"id": "M12", "file": "optimizer.py", "operator": "balance-over-supply",
     "description": "demand balance is solved for 110% of the actual hourly load",
     "old": '        prob += pulp.lpSum(vp[r["resource_id"]][t] for r in resources if vp[r["resource_id"]][t] is not None) == demand[h0 + t]',
     "new": '        prob += pulp.lpSum(vp[r["resource_id"]][t] for r in resources if vp[r["resource_id"]][t] is not None) == demand[h0 + t] * 1.10'},
    {"id": "M13", "file": "optimizer.py", "operator": "renewable-capacity-relaxed",
     "description": "wind/solar availability caps are multiplied by ten",
     "old": '            vp[rid] = [pulp.LpVariable(_vname(rid, "p", t), lowBound=0,\n                                       upBound=cap * avail[rid][h0 + t]) for t in range(T)]',
     "new": '            vp[rid] = [pulp.LpVariable(_vname(rid, "p", t), lowBound=0,\n                                       upBound=10.0 * cap * avail[rid][h0 + t]) for t in range(T)]'},
    {"id": "M14", "file": "migrate.py", "operator": "history-skipped",
     "description": "history backfill table is never loaded",
     "old": '        db.load_history(conn, dataset.catalog, dataset.history)',
     "new": '        pass  # mutant: history load skipped'},
]


def _posix(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


def compose(args):
    return subprocess.run(["docker", "compose", "-f", str(COMPOSE_FILE), "-p", PROJECT] + args,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def check_mutants():
    problems = []
    for m in MUTANTS:
        text = (REFERENCE / m["file"]).read_text(encoding="utf-8")
        n = text.count(m["old"])
        if n != 1:
            problems.append("%s: context occurs %d times in %s" % (m["id"], n, m["file"]))
    return problems


def stage_mutant(m):
    dest = STAGING / m["id"] / "gridshift"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(REFERENCE, dest)
    target = dest / m["file"]
    text = target.read_text(encoding="utf-8")
    if text.count(m["old"]) != 1:
        raise RuntimeError("mutant %s context not unique" % m["id"])
    target.write_text(text.replace(m["old"], m["new"], 1), encoding="utf-8")
    return STAGING / m["id"]


def run_mutant(m, timeout=1500):
    staging = stage_mutant(m)
    inner = ("rm -f /app/gridshift/*.py && cp /mutant/gridshift/*.py /app/gridshift/ && "
             "python -m pytest /tests/test_outputs.py -q --tb=line")
    cmd = ["docker", "compose", "-f", str(COMPOSE_FILE), "-p", PROJECT, "run", "--rm", "-T",
           "-v", _posix(TESTS) + ":/tests:ro", "-v", _posix(staging) + ":/mutant:ro",
           "app", "bash", "-c", inner]
    started = time.time()
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    elapsed = round(time.time() - started, 1)
    output = proc.stdout + "\n" + proc.stderr
    failed = sorted(set(re.findall(r"FAILED [^\s:]*::(\w+)", output)))
    return {"id": m["id"], "file": m["file"], "operator": m["operator"], "description": m["description"],
            "killed": proc.returncode != 0, "pytest_exit": proc.returncode, "elapsed_seconds": elapsed,
            "failed_tests": failed, "failed_count": len(failed),
            "summary": [ln for ln in output.splitlines() if re.search(r"\d+ failed|\d+ passed|error", ln)][-1:]}


def write_report(results):
    lines = ["# AC3 Mutation Testing Report", "",
             "- Task: GridShift B4 energy dispatch large-scale migration and upgrade (pid 16857)",
             "- Method: single non-equivalent source mutation applied to the reference implementation; full hidden grading suite re-run inside the task container",
             "- Mutants defined: %d" % len(results),
             "- Mutants killed: %d" % sum(1 for r in results if r["killed"]),
             "- Mutation score: %.1f%%" % (100.0 * sum(1 for r in results if r["killed"]) / max(1, len(results))),
             "- Machine-readable log: [docs/ac3-mutation.jsonl](ac3-mutation.jsonl)", "",
             "| ID | File | Operator | Mutation | Killed | Exit | Failed tests | Examples |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        ex = ", ".join(r["failed_tests"][:3]) if r["failed_tests"] else "(not captured)"
        lines.append("| %s | %s | %s | %s | %s | %s | %d | %s |" % (
            r["id"], r["file"], r["operator"], r["description"], "yes" if r["killed"] else "NO",
            r["pytest_exit"], r["failed_count"], ex))
    lines += ["", "Last run summary lines:", ""]
    for r in results:
        lines.append("- %s: %s" % (r["id"], (r.get("summary") or [""])[0]))
    REPORT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with JSONL.open("w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="only validate mutant contexts")
    parser.add_argument("--only", default="", help="comma separated mutant ids")
    parser.add_argument("--no-build", action="store_true")
    args = parser.parse_args(argv)
    problems = check_mutants()
    if problems:
        for p in problems:
            print("CONTEXT PROBLEM: " + p)
        return 2
    print("all %d mutant contexts match exactly once" % len(MUTANTS))
    if args.check:
        return 0
    only = [x.strip() for x in args.only.split(",") if x.strip()]
    selected = [m for m in MUTANTS if not only or m["id"] in only]
    base = ["docker", "compose", "-f", str(COMPOSE_FILE), "-p", PROJECT]
    compose(["down", "-v", "--remove-orphans"])
    if not args.no_build:
        b = compose(["build", "app"])
        if b.returncode != 0:
            print(b.stdout + b.stderr)
            return 60
    results = []
    if JSONL.is_file() and only:
        for line in JSONL.read_text(encoding="utf-8").splitlines():
            if line.strip():
                results.append(json.loads(line))
    for m in selected:
        try:
            r = run_mutant(m)
        except subprocess.TimeoutExpired:
            r = {"id": m["id"], "file": m["file"], "operator": m["operator"], "description": m["description"],
                 "killed": False, "pytest_exit": None, "elapsed_seconds": None, "failed_tests": [],
                 "failed_count": 0, "summary": ["TIMEOUT"]}
        r["recorded_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        merged = [x for x in results if x["id"] == r["id"]]
        merged.append(r) if not merged else merged.__setitem__(0, r)
        results = [x for x in results if x["id"] != r["id"]] + [r]
        print("%s killed=%s exit=%s failed=%d %.1fs %s" % (r["id"], r["killed"], r["pytest_exit"],
                                                         r["failed_count"], r["elapsed_seconds"] or 0,
                                                         (r.get("summary") or [""])[0]), flush=True)
    order = {m["id"]: i for i, m in enumerate(MUTANTS)}
    results.sort(key=lambda r: order.get(r["id"], 999))
    compose(["down", "-v", "--remove-orphans"])
    write_report(results)
    killed = sum(1 for r in results if r["killed"])
    print("MUTATION_SCORE %d/%d killed" % (killed, len(results)))
    return 0 if killed == len(results) == len(MUTANTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
