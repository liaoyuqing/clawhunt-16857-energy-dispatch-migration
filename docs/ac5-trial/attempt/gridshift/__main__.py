"""CLI entry point: python -m gridshift {migrate,solve,verify}."""
import argparse
import sys

from .common import DEFAULT_DSN, DEFAULT_LEGACY_DIR, DEFAULT_OUT_DIR


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m gridshift")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("migrate", "solve", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--legacy-dir", default=DEFAULT_LEGACY_DIR)
        p.add_argument("--dsn", default=DEFAULT_DSN)
        p.add_argument("--out", default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)
    if args.command == "migrate":
        from .migrate import migrate
        migrate(args.legacy_dir, args.dsn, args.out)
        return 0
    if args.command == "solve":
        from .dispatch import run_solve
        run_solve(args.legacy_dir, args.dsn, args.out)
        return 0
    from .verify import verify
    report = verify(args.legacy_dir, args.dsn, args.out)
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
