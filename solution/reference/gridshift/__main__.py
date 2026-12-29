"""CLI entry point: python -m gridshift {migrate,solve,verify}."""
import argparse
import sys

from .config import DEFAULT_DSN, DEFAULT_LEGACY_DIR, DEFAULT_OUT_DIR
from .migrate import run_migrate
from .solve import run_solve
from .verify import run_verify


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m gridshift", description="GridShift B4 migration and dispatch upgrade")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("migrate", "solve", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--legacy-dir", default=DEFAULT_LEGACY_DIR)
        p.add_argument("--dsn", default=DEFAULT_DSN)
        p.add_argument("--out", default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)
    if args.command == "migrate":
        run_migrate(args.legacy_dir, args.dsn, args.out)
        return 0
    if args.command == "solve":
        run_solve(args.legacy_dir, args.dsn, args.out)
        return 0
    report = run_verify(args.legacy_dir, args.dsn, args.out)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
