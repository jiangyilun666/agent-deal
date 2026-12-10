"""Shared helpers for the CLI test suite."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agent_deal.cli.main import main

#: Fixed fake-clock start so every timestamp in a CLI run is byte-stable.
CLI_NOW = datetime(2024, 1, 1, 0, 0, 0, 0, tzinfo=UTC)
CLI_NOW_ISO = "2024-01-01T00:00:00.000000Z"
CLI_LATER_ISO = "2024-01-01T00:01:01.000000Z"  # 61 seconds after CLI_NOW

#: Fixed test-report content used by the golden success path.
REPORT_CONTENT = b'{"failures":0,"total":12}'

#: A valid 64-lowercase-hex artifact hash for deliver commands.
ARTIFACT_HASH = "a" * 64

from tests.factories import BUYER_DID, SELLER_DID  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent


def base_argv(db: Path, *cmd: str, json_output: bool = True) -> list[str]:
    """Build an argv list with the deterministic global options."""
    argv = ["--db", str(db), "--clock", "fake", "--now", CLI_NOW_ISO]
    if json_output:
        argv.append("--json")
    return [*argv, *cmd]


def run_cli(*cmd: str) -> int:
    """Run ``main`` and return its exit code (output goes to stdout)."""
    return main(list(cmd))


def propose_cmd(
    verification: str = "tests.report:1.0.0",
    arbitration: str = "fixed.refund:1.0.0",
    *extra: str,
) -> list[str]:
    return [
        "propose", "--trade-id", "trd_1", "--buyer", BUYER_DID, "--seller", SELLER_DID,
        "--amount", "12000", "--currency", "USD",
        "--verification-policy", verification, "--arbitration-policy", arbitration,
        *extra,
    ]


def deliver_cmd(command_id: str = "c3", artifact_hash: str = ARTIFACT_HASH) -> list[str]:
    return [
        "deliver", "--trade-id", "trd_1", "--delivery-id", "dly_1",
        "--artifact-hash", artifact_hash, "--command-id", command_id,
    ]


def success_cmds(report_path: Path) -> list[list[str]]:
    """Deterministic full success path (golden snapshot)."""
    return [
        propose_cmd(),
        ["fund", "--trade-id", "trd_1", "--command-id", "c2"],
        deliver_cmd(),
        ["evidence", "add", "--trade-id", "trd_1", "--kind", "test_report",
         "--file", str(report_path), "--command-id", "c4"],
        ["verify", "--trade-id", "trd_1", "--command-id", "c5"],
        ["settle", "--trade-id", "trd_1", "--command-id", "c6"],
        ["show", "--trade-id", "trd_1"],
        ["timeline", "--trade-id", "trd_1"],
        ["ledger", "--trade-id", "trd_1"],
        ["audit", "--trade-id", "trd_1"],
        ["report", "--trade-id", "trd_1"],
    ]


def dispute_cmds() -> list[list[str]]:
    """Deterministic full dispute -> refund path (golden snapshot)."""
    return [
        propose_cmd(verification="always.fail:1.0.0"),
        ["fund", "--trade-id", "trd_1", "--command-id", "c2"],
        deliver_cmd(),
        ["verify", "--trade-id", "trd_1", "--command-id", "c4"],
        ["arbitrate", "--trade-id", "trd_1", "--action", "refund", "--command-id", "c5"],
        ["show", "--trade-id", "trd_1"],
        ["timeline", "--trade-id", "trd_1"],
        ["ledger", "--trade-id", "trd_1"],
        ["audit", "--trade-id", "trd_1"],
        ["report", "--trade-id", "trd_1"],
    ]


def split_cmds() -> list[list[str]]:
    """Deterministic dispute -> split path (golden snapshot)."""
    return [
        propose_cmd(verification="always.fail:1.0.0"),
        ["fund", "--trade-id", "trd_1", "--command-id", "c2"],
        deliver_cmd(),
        ["verify", "--trade-id", "trd_1", "--command-id", "c4"],
        ["arbitrate", "--trade-id", "trd_1", "--action", "split", "--seller-bps", "4000",
         "--command-id", "c5"],
        ["show", "--trade-id", "trd_1"],
        ["timeline", "--trade-id", "trd_1"],
        ["ledger", "--trade-id", "trd_1"],
        ["audit", "--trade-id", "trd_1"],
        ["report", "--trade-id", "trd_1"],
    ]


def timeout_cmds() -> list[tuple[str, list[str]]]:
    """Deterministic delivery-timeout path (golden snapshot): tick at +61s."""
    return [
        (CLI_NOW_ISO, propose_cmd("tests.report:1.0.0", "fixed.refund:1.0.0",
                                  "--delivery-timeout", "60")),
        (CLI_NOW_ISO, ["fund", "--trade-id", "trd_1", "--command-id", "c2"]),
        (CLI_LATER_ISO, ["tick"]),
        (CLI_LATER_ISO, ["show", "--trade-id", "trd_1"]),
        (CLI_LATER_ISO, ["timeline", "--trade-id", "trd_1"]),
        (CLI_LATER_ISO, ["ledger", "--trade-id", "trd_1"]),
        (CLI_LATER_ISO, ["audit", "--all"]),
    ]
