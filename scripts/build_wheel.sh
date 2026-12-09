#!/usr/bin/env bash
# Build the wheel + sdist and assert the wheel carries only package files.
set -eu

cd "$(dirname "$0")/.."
PY="${PYTHON:-python}"
DIST="${DIST:-dist}"

rm -rf "$DIST"
"$PY" -m build --no-isolation --outdir "$DIST"

WHEEL=$(ls "$DIST"/agent_deal-*.whl | head -1)
echo
echo "wheel: $WHEEL"

"$PY" - "$WHEEL" <<'PY'
import sys
import zipfile

wheel = sys.argv[1]
with zipfile.ZipFile(wheel) as archive:
    names = archive.namelist()

bad = [
    name
    for name in names
    if name.startswith(("tests/", "fixtures/", "examples/", "scripts/"))
    or "__pycache__" in name
    or name.endswith(".pyc")
]
if bad:
    print("UNEXPECTED entries in the wheel:")
    for name in bad:
        print("  " + name)
    raise SystemExit(1)

print(f"wheel is clean: {len(names)} entries")
for name in sorted(names):
    print("  " + name)
PY

SDIST=$(ls "$DIST"/agent_deal-*.tar.gz 2>/dev/null | head -1 || true)
if [ -n "$SDIST" ]; then
    echo
    echo "sdist: $SDIST"
fi
