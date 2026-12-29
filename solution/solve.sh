#!/usr/bin/env bash
# Reference solution: install the upgraded GridShift implementation over the legacy baseline.
set -euo pipefail
SOLUTION_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${GRIDSHIFT_APP_DIR:-/app}"
rm -f "$APP_DIR"/gridshift/*.py
cp -f "$SOLUTION_DIR"/reference/gridshift/*.py "$APP_DIR/gridshift/"
python -m compileall -q "$APP_DIR/gridshift"
echo "reference solution applied to $APP_DIR/gridshift"
