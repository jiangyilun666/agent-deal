#!/usr/bin/env bash
# Assert the CLI's exit-code contract through the real CLI entry point.
#
# Exit code 1 is INTENTIONALLY not used by agent-deal: there is no
# "incompatible" semantics (nothing like docker's "daemon mismatch"), so a
# general failure exits 10 instead. We document that here rather than assert it.
#
# Scenarios: 0 success, 2 guard rejection, 3 integrity, 4 idempotency conflict,
# 5 concurrency, 6 predicate infrastructure, 10 unclassified AgentDealError.
set -u

cd "$(dirname "$0")/.."

PY="${PYTHON:-python}"
export PYTHONPATH="src${PYTHONPATH:+:$PYTHONPATH}"
NOW="2024-01-01T00:00:00.000000Z"
ARTIFACT="aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
# v2.0.0 requires every event to be signed, so these must be DIDs the CLI
# actually holds keys for: the deterministic demo keyring.
BUYER="did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
SELLER="did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

# Native (not MSYS) temp dir: the venv Python cannot open a "/tmp/..." path on Windows.
TMP="$("$PY" -c 'import tempfile; print(tempfile.mkdtemp(prefix="agent-deal-exit-"))')"
trap '"$PY" -c "import shutil,sys; shutil.rmtree(sys.argv[1], ignore_errors=True)" "$TMP"' EXIT

pass=0
fail=0

check_code() {
  local expected="$1"
  local label="$2"
  shift 2
  "$@" >/dev/null 2>&1
  local actual=$?
  if [ "$actual" -eq "$expected" ]; then
    echo "ok   ${label} -> ${expected}"
    pass=$((pass + 1))
  else
    echo "FAIL ${label} -> ${actual} (expected ${expected})"
    fail=$((fail + 1))
  fi
}

cli() {
  local db="$1"
  shift
  "$PY" -m agent_deal --db "$db" --clock fake --now "$NOW" --json "$@" >/dev/null 2>&1
}

propose() {
  local db="$1"
  local verification="${2:-always.pass:1.0.0}"
  cli "$db" propose --trade-id trd_1 --buyer "$BUYER" --seller "$SELLER" --amount 12000 --currency USD --verification-policy "$verification" --arbitration-policy fixed.refund:1.0.0
}

deliver() {
  cli "$1" deliver --trade-id trd_1 --delivery-id dly_1 --artifact-hash "$ARTIFACT" --command-id c3
}

# 0: success
check_code 0 "success (init)" "$PY" -m agent_deal --db "$TMP/ok.db" --clock fake init

# 2: guard rejection -- cancel a delivered trade without mutual consent
DB2="$TMP/guard.db"
propose "$DB2"
cli "$DB2" fund --trade-id trd_1 --command-id c2
deliver "$DB2"
check_code 2 "guard rejection (cancel without consent)" "$PY" -m agent_deal --db "$DB2" --clock fake --now "$NOW" --json cancel --trade-id trd_1 --reason x --command-id c4

# 3: integrity -- tamper an event hash, then audit
DB3="$TMP/integrity.db"
propose "$DB3"
cli "$DB3" fund --trade-id trd_1 --command-id c2
ZEROS=$(printf '0%.0s' $(seq 1 64))
"$PY" -c "import sqlite3,sys; c=sqlite3.connect(sys.argv[1]); c.execute('UPDATE events SET hash=? WHERE seq=1', (sys.argv[2],)); c.commit()" "$DB3" "$ZEROS"
check_code 3 "integrity (tampered chain)" "$PY" -m agent_deal --db "$DB3" --clock fake --now "$NOW" --json audit --trade-id trd_1

# 4: idempotency conflict -- same command id, different command
DB4="$TMP/idem.db"
propose "$DB4"
cli "$DB4" fund --trade-id trd_1 --command-id X
deliver "$DB4"
check_code 4 "idempotency conflict" "$PY" -m agent_deal --db "$DB4" --clock fake --now "$NOW" --json verify --trade-id trd_1 --command-id X

# 5: concurrency -- simulated concurrent write (the condition is environmental,
#    so it is injected into the real CLI entry point rather than raced).
DB5="$TMP/concurrency.db"
propose "$DB5"
check_code 5 "concurrency (simulated)" "$PY" -c '
import sys
from agent_deal.cli.main import main
from agent_deal.errors import ConcurrencyError
from agent_deal.store import SqliteStore

def boom(self, draft, idempotency_key, expected_version=None):
    raise ConcurrencyError(1, 2)

SqliteStore.append_event = boom
sys.exit(main(sys.argv[1:]))
' --db "$DB5" --clock fake --now "$NOW" --json fund --trade-id trd_1 --command-id c2

# 6: predicate infrastructure -- simulated crashing predicate
DB6="$TMP/infra.db"
propose "$DB6"
cli "$DB6" fund --trade-id trd_1 --command-id c2
deliver "$DB6"
check_code 6 "predicate infrastructure (simulated)" "$PY" -c '
import sys
from agent_deal.cli.main import main
from agent_deal.policies import AlwaysPassPredicate
from agent_deal.policies.protocol import VerificationResult

def crashing(self, trade, delivery, evidence):
    return VerificationResult(passed=False, reason="boom", evidence_refs=(),
                              infrastructure_error=True)

AlwaysPassPredicate.verify = crashing
sys.exit(main(sys.argv[1:]))
' --db "$DB6" --clock fake --now "$NOW" --json verify --trade-id trd_1 --command-id c5

# 10: unclassified -- an illegal transition (settle before verify)
DB10="$TMP/unclassified.db"
propose "$DB10"
check_code 10 "unclassified (illegal transition)" "$PY" -m agent_deal --db "$DB10" --clock fake --now "$NOW" --json settle --trade-id trd_1 --command-id c2

echo
echo "${pass} passed, ${fail} failed (exit code 1 is N/A: no 'incompatible' semantics)"
[ "$fail" -eq 0 ]
