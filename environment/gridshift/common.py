"""Minimal constants for the legacy baseline package."""
import os
from datetime import datetime, timedelta, timezone

UTC = timezone.utc
HORIZON_START = datetime(2026, 3, 20, tzinfo=UTC)
HORIZON_HOURS = 720
SUBSTATIONS = ["sub-%02d" % i for i in range(1, 13)]
DEFAULT_DSN = os.environ.get("GRIDSHIFT_DSN", "postgresql://gridshift@db:5432/gridshift")
DEFAULT_LEGACY_DIR = os.environ.get("GRIDSHIFT_LEGACY_DIR", "/app/legacy")
DEFAULT_OUT_DIR = os.environ.get("GRIDSHIFT_OUT_DIR", "/app/out")
