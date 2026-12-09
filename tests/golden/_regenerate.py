"""Regenerate the ``tests/golden/`` snapshots.

Usage::

    PYTHONIOENCODING=utf-8 python tests/golden/_regenerate.py

The ``PYTHONIOENCODING`` part is not optional on Windows: the CLI prints UTF-8
Markdown/JSON, and a GBK console would write mojibake into the golden files.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "src"))

from tests.cli_helpers import (  # noqa: E402
    REPORT_CONTENT,
    dispute_cmds,
    split_cmds,
    success_cmds,
    timeout_cmds,
)

NOW = "2024-01-01T00:00:00.000000Z"
ENV = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src"), "PYTHONIOENCODING": "utf-8"}
GOLDEN = REPO_ROOT / "tests" / "golden"


def _run(db: Path, cmds: list) -> bytes:
    out = b""
    for step in cmds:
        step_now, cmd = step if isinstance(step, tuple) else (NOW, step)
        argv = ["--db", str(db), "--clock", "fake", "--now", step_now, "--json", *cmd]
        result = subprocess.run(
            [sys.executable, "-m", "agent_deal", *argv], capture_output=True, env=ENV
        )
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        out += result.stdout
    return out


def _report_markdown(db: Path, cmds: list) -> bytes:
    _run(db, cmds)
    argv = ["--db", str(db), "--clock", "fake", "--now", NOW,
            "report", "--trade-id", "trd_1", "--format", "markdown"]
    result = subprocess.run(
        [sys.executable, "-m", "agent_deal", *argv], capture_output=True, env=ENV
    )
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    return result.stdout


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="agent-deal-golden-"))
    report = tmp / "report.json"
    report.write_bytes(REPORT_CONTENT)

    (GOLDEN / "success.json").write_bytes(_run(tmp / "s.db", success_cmds(report)))
    (GOLDEN / "dispute.json").write_bytes(_run(tmp / "d.db", dispute_cmds()))
    (GOLDEN / "split.json").write_bytes(_run(tmp / "sp.db", split_cmds()))
    (GOLDEN / "timeout.json").write_bytes(_run(tmp / "t.db", timeout_cmds()))
    (GOLDEN / "report_success.md").write_bytes(
        _report_markdown(tmp / "rs.db", success_cmds(report))
    )
    (GOLDEN / "report_dispute_refund.md").write_bytes(
        _report_markdown(tmp / "rd.db", dispute_cmds())
    )

    for path in sorted(GOLDEN.glob("*")):
        if path.is_file() and path.suffix in (".json", ".md"):
            print(f"{path.name}: {path.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
