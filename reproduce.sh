#!/usr/bin/env bash
# One-command end-to-end verification for the Agent Trust Stack (ATS).
#
#   ./reproduce.sh          # full run: temp venv + editable installs + all
#                           # four test suites + full-stack demo + conformance
#   ./reproduce.sh --fast   # demo + conformance only (the end-to-end proof)
#
# The script never touches your global Python environment: it creates a
# throw-away virtualenv, installs the four components in editable mode, and
# removes everything on exit (set KEEP=1 to keep the venv for inspection).
set -u
set -o pipefail

GREEN=$'\033[1;32m'
RED=$'\033[1;31m'
YELLOW=$'\033[1;33m'
RESET=$'\033[0m'

FAST=0
for arg in "$@"; do
  case "$arg" in
    --fast) FAST=1 ;;
    -h | --help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      printf '%s\n' "${RED}unknown option: $arg${RESET}" >&2
      exit 2
      ;;
  esac
done

step() { printf '%s\n' "${GREEN}==> $*${RESET}"; }
ok() { printf '%s\n' "${GREEN}OK  $*${RESET}"; }
warn() { printf '%s\n' "${YELLOW}WARN $*${RESET}"; }
die() {
  printf '%s\n' "${RED}FAIL $*${RESET}" >&2
  exit 1
}

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT" || die "cannot enter $ROOT"
START=$SECONDS

TMP="${TMPDIR:-/tmp}/ats-reproduce.$$"
mkdir -p "$TMP" || die "cannot create $TMP"
cleanup() {
  if [ "${KEEP:-0}" = "1" ]; then
    printf '%s\n' "${YELLOW}kept temp dir: $TMP${RESET}"
  else
    rm -rf "$TMP"
  fi
}
trap cleanup EXIT

# ---------------------------------------------------------------- a. python ---
step "a. checking Python (needs >= 3.11)"
PY=""
for candidate in python3 python3.13 python3.12 python3.11 python; do
  if command -v "$candidate" >/dev/null 2>&1 &&
    "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
      >/dev/null 2>&1; then
    PY="$(command -v "$candidate")"
    break
  fi
done
[ -n "$PY" ] || die "no runnable Python >= 3.11 found on PATH"
ok "python: $("$PY" --version 2>&1)"

# --------------------------------------------------- b. temp venv + installs ---
step "b. creating a throw-away virtualenv in $TMP/venv"
"$PY" -m venv "$TMP/venv" || die "python -m venv failed (install python3-venv?)"
if [ -x "$TMP/venv/bin/python" ]; then
  VPY="$TMP/venv/bin/python"
elif [ -x "$TMP/venv/Scripts/python.exe" ]; then
  VPY="$TMP/venv/Scripts/python.exe"
else
  die "could not find the venv interpreter"
fi
"$VPY" -m pip install --quiet --disable-pip-version-check \
  "pytest>=8" "pytest-cov>=5" "hypothesis>=6.100" ||
  die "could not install the test tooling"

component_dir() {
  local name="$1" local_dir clone
  if [ "$name" = "agent-deal" ]; then
    printf '%s' "$ROOT"
    return 0
  fi
  local_dir="$ROOT/../$name"
  if [ -f "$local_dir/pyproject.toml" ]; then
    (cd "$local_dir" && pwd)
    return 0
  fi
  clone="$TMP/src/$name"
  if [ -f "$clone/pyproject.toml" ]; then
    printf '%s' "$clone"
    return 0
  fi
  mkdir -p "$TMP/src"
  warn "sibling checkout ../$name not found, cloning it (shallow) into $clone"
  git clone --depth 1 --quiet "https://github.com/jiangyilun666/$name.git" "$clone" ||
    die "could not clone $name"
  printf '%s' "$clone"
}

step "b. installing four components in editable mode"
DEAL="$ROOT"
SANDBOX="$(component_dir agent-sandbox)"
SUPPLY="$(component_dir agent-supply)"
CONTRACT="$(component_dir agent-contract)"
step "b. pip install -e $DEAL $SANDBOX $SUPPLY $CONTRACT"
"$VPY" -m pip install --quiet --disable-pip-version-check \
  -e "$DEAL" -e "$SANDBOX" -e "$SUPPLY" -e "$CONTRACT" ||
  die "editable install failed for one of the components"
ok "four components installed in editable mode"

# ------------------------------------------------------------ c. test suites ---
if [ "$FAST" -eq 1 ]; then
  warn "c. --fast: skipping the four test suites (the demo and vectors below are"
  warn "   the end-to-end proof; run without --fast for the full verification)"
else
  step "c. running all four test suites"
  TOTAL_PASSED=0
  for name in agent-contract agent-supply agent-sandbox agent-deal; do
    dir="$(component_dir "$name")"
    log="$TMP/$name.log"
    step "c. pytest $name"
    if ! (cd "$dir" && "$VPY" -m pytest -q >"$log" 2>&1); then
      tail -n 30 "$log" >&2
      die "$name tests failed"
    fi
    summary="$(grep -E '[0-9]+ passed' "$log" | tail -n 1)"
    [ -n "$summary" ] || die "no pytest summary found for $name"
    count="$(printf '%s' "$summary" | awk '{print $1}')"
    case "$count" in
      '' | *[!0-9]*) die "could not parse pass count for $name ($summary)" ;;
    esac
    TOTAL_PASSED=$((TOTAL_PASSED + count))
    ok "$name: $summary"
  done
  ok "four suites passed: $TOTAL_PASSED tests"
fi

# -------------------------------------------------------------------- d. demo --
step "d. running the full-stack demo and extracting the verdict"
demo_tmp="$TMP/demo-tmp"
mkdir -p "$demo_tmp"
if ! (cd "$ROOT" && TMPDIR="$demo_tmp" TMP="$demo_tmp" TEMP="$demo_tmp" \
  "$VPY" examples/run_full_stack_demo.py >"$TMP/demo.log" 2>&1); then
  tail -n 30 "$TMP/demo.log" >&2
  die "full-stack demo failed"
fi
grep -E 'VERIFIED|SETTLED' "$TMP/demo.log" | sed 's/^/    /'
grep -q 'VERIFIED' "$TMP/demo.log" || die "demo did not reach VERIFIED"
grep -q 'SETTLED' "$TMP/demo.log" || die "demo did not reach SETTLED"
ok "demo reached VERIFIED -> SETTLED"

# ----------------------------------------------------------- e. conformance ---
step "e. running the 6 language-agnostic conformance vectors"
if ! (cd "$ROOT" && "$VPY" spec/conformance-tests/run_reference.py \
  >"$TMP/conformance.log" 2>&1); then
  cat "$TMP/conformance.log" >&2
  die "conformance vectors failed"
fi
cat "$TMP/conformance.log"
grep -q 'conformance: 6 cases checked' "$TMP/conformance.log" ||
  die "expected 6 conformance cases"
ok "6 conformance vectors passed"

# ------------------------------------------------------------------- verdict --
printf '\n%s\n' "${GREEN}============================================================${RESET}"
printf '%s\n' "${GREEN}  ✅ ALL TESTS PASSED - ATS STACK IS FULLY REPRODUCIBLE${RESET}"
printf '%s\n' "${GREEN}============================================================${RESET}"
printf '%s\n' "elapsed: $((SECONDS - START))s (temp venv removed on exit)"
