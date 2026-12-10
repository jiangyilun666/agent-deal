#!/usr/bin/env bash
# The four-part release gate. Any failure aborts with a non-zero exit code.
set -eu

cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"

echo "== pytest (+ coverage >= 95%) =="
"$PY" -m pytest -q --cov=agent_deal --cov-fail-under=95

echo
echo "== ruff =="
"$PY" -m ruff check .

echo
echo "== mypy =="
"$PY" -m mypy src

echo
echo "== exit-code contract =="
PYTHON="$PY" bash scripts/check_exit_codes.sh

echo
echo "Ready to tag 2.0.1"
