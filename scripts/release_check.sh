#!/usr/bin/env bash
# The four-part release gate. Any failure aborts with a non-zero exit code.
set -eu

cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"

echo "== pytest (+ coverage >= 95%) =="
"$PY" -m pytest -q \
  --cov=agent_deal.machine \
  --cov=agent_deal.store \
  --cov=agent_deal.evidence \
  --cov=agent_deal.ledger \
  --cov=agent_deal.policies \
  --cov=agent_deal.engine \
  --cov=agent_deal.cli \
  --cov=agent_deal.demo \
  --cov=agent_deal.observability \
  --cov=agent_deal.security \
  --cov=agent_deal.sanitizer \
  --cov=agent_deal.watcher \
  --cov=agent_deal.crypto \
  --cov=agent_deal.policy \
  --cov=agent_deal.server \
  --cov=agent_deal.async_kernel --cov=agent_deal.snapshot --cov=agent_deal.trust --cov=agent_deal.sync --cov=agent_deal.economics --cov=agent_deal.merkle --cov=agent_deal.dag --cov=agent_deal.net \
  --cov-fail-under=95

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
echo "Ready to tag 0.1.0"
