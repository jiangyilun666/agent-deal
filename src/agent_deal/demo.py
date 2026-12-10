"""agent-deal demo: four scenarios driven through the real CLI (subprocess).

Every step shells out to ``python -m agent_deal ... --json`` so the demo exercises
the same path a human would, never the engine directly.  Each scenario ends with
``audit --all``.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

NOW = "2024-01-01T00:00:00.000000Z"
LATER = "2024-01-01T00:01:01.000000Z"  # 61 seconds after NOW

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_FIXTURES = _REPO_ROOT / "fixtures"
_SRC = _REPO_ROOT / "src"


def _env() -> dict[str, str]:
    return {**os.environ, "PYTHONPATH": str(_SRC), "PYTHONIOENCODING": "utf-8"}


def _cli_raw(db: Path, now: str, *args: str) -> tuple[int, dict]:
    argv = [
        sys.executable, "-m", "agent_deal",
        "--db", str(db), "--clock", "fake", "--now", now, "--json", *args,
    ]
    result = subprocess.run(argv, capture_output=True, text=True, env=_env())  # noqa: S603
    return result.returncode, json.loads(result.stdout)


def _cli(db: Path, now: str, *args: str) -> dict:
    code, envelope = _cli_raw(db, now, *args)
    if code != 0:
        raise SystemExit(f"command failed ({code}): {envelope}")
    return envelope["data"]


def _summarize(data: object) -> str:
    if isinstance(data, list):
        return f"tick -> {len(data)} result(s)"
    if not isinstance(data, dict):
        return str(data)
    if "status" in data:
        parts = [f"status={data['status']}"]
        for key in ("reserved_minor", "released_minor", "refunded_minor"):
            if key in data:
                parts.append(f"{key}={data[key]}")
        return " ".join(parts)
    if "kind" in data:
        return f"evidence kind={data['kind']} sha={str(data.get('sha256', ''))[:12]}…"
    return json.dumps(data, ensure_ascii=False)[:80]


def _step(label: str, db: Path, now: str, *args: str) -> object:
    data = _cli(db, now, *args)
    print(f"  {label:<14} {_summarize(data)}")
    return data


def _print_ledger(db: Path, now: str, trade_id: str = "trd_1") -> None:
    data = _cli(db, now, "ledger", "--trade-id", trade_id)
    for txn in data["entries"]:
        amount = txn["amount"]
        print(
            f"  {'ledger':<14} {txn['txn_id']} {txn['op']} "
            f"{amount['minor']} {amount['currency']} {txn['account_from']} -> {txn['account_to']}"
        )


def _print_audit(db: Path, now: str) -> bool:
    code, envelope = _cli_raw(db, now, "audit", "--all")
    data = envelope["data"]
    for report in data["trades"]:
        print(
            f"  {'audit':<14} {report['trade_id']}: chain_ok={report['chain_ok']} "
            f"evidence_ok={report['evidence_ok']} ledger_ok={report['ledger_ok']}"
        )
    print(
        f"  {'audit':<14} {data['total']} trade(s), {data['healthy']} healthy, "
        f"{data['anomalies']} anomalous"
    )
    return code == 0


def _propose_args(
    verification: str = "tests.report:1.0.0",
    arbitration: str = "fixed.refund:1.0.0",
    *extra: str,
) -> list[str]:
    return [
        "propose", "--trade-id", "trd_1", "--buyer",
        "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9",
        "--seller", "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww",
        "--amount", "12000", "--currency", "USD",
        "--verification-policy", verification, "--arbitration-policy", arbitration,
        *extra,
    ]


def scenario_success(tmp: Path) -> bool:
    print("=== scenario: success ===")
    db = tmp / "success.db"
    _step("propose", db, NOW, *_propose_args())
    _step("fund", db, NOW, "fund", "--trade-id", "trd_1", "--command-id", "c2")
    _step("deliver", db, NOW, "deliver", "--trade-id", "trd_1", "--delivery-id", "dly_1",
          "--artifact-file", str(_FIXTURES / "good_repo" / "manifest.json"), "--command-id", "c3")
    _step("evidence", db, NOW, "evidence", "add", "--trade-id", "trd_1", "--kind", "test_report",
          "--file", str(_FIXTURES / "good_repo" / "test_report.json"), "--command-id", "c4")
    _step("verify", db, NOW, "verify", "--trade-id", "trd_1", "--command-id", "c5")
    _step("settle", db, NOW, "settle", "--trade-id", "trd_1", "--command-id", "c6")
    _print_ledger(db, NOW)
    return _print_audit(db, NOW)


def _dispute_prelude(tmp: Path, db: Path) -> None:
    _step("propose", db, NOW, *_propose_args())
    _step("fund", db, NOW, "fund", "--trade-id", "trd_1", "--command-id", "c2")
    _step("deliver", db, NOW, "deliver", "--trade-id", "trd_1", "--delivery-id", "dly_1",
          "--artifact-file", str(_FIXTURES / "bad_repo" / "manifest.json"), "--command-id", "c3")
    _step("evidence", db, NOW, "evidence", "add", "--trade-id", "trd_1", "--kind", "test_report",
          "--file", str(_FIXTURES / "bad_repo" / "test_report.json"), "--command-id", "c4")
    _step("verify", db, NOW, "verify", "--trade-id", "trd_1", "--command-id", "c5")
    buyer_log = tmp / "buyer_log.txt"
    buyer_log.write_text("buyer: the delivered manifest does not build", encoding="utf-8")
    seller_log = tmp / "seller_log.txt"
    seller_log.write_text("seller: it builds on my machine", encoding="utf-8")
    _step("evidence-buyer", db, NOW, "evidence", "add", "--trade-id", "trd_1", "--kind", "log",
          "--file", str(buyer_log), "--party", "buyer", "--command-id", "c6")
    _step("evidence-seller", db, NOW, "evidence", "add", "--trade-id", "trd_1", "--kind", "log",
          "--file", str(seller_log), "--party", "seller", "--command-id", "c7")


def scenario_dispute_refund(tmp: Path) -> bool:
    print("=== scenario: dispute-refund ===")
    db = tmp / "dispute_refund.db"
    _dispute_prelude(tmp, db)
    _step("arbitrate", db, NOW, "arbitrate", "--trade-id", "trd_1", "--action", "refund",
          "--command-id", "c8")
    _print_ledger(db, NOW)
    return _print_audit(db, NOW)


def scenario_dispute_split(tmp: Path) -> bool:
    print("=== scenario: dispute-split ===")
    db = tmp / "dispute_split.db"
    _dispute_prelude(tmp, db)
    _step("arbitrate", db, NOW, "arbitrate", "--trade-id", "trd_1", "--action", "split",
          "--seller-bps", "4000", "--command-id", "c8")
    _print_ledger(db, NOW)
    return _print_audit(db, NOW)


def scenario_timeout(tmp: Path) -> bool:
    print("=== scenario: timeout ===")
    db = tmp / "timeout.db"
    _step("propose", db, NOW, *_propose_args("tests.report:1.0.0", "fixed.refund:1.0.0",
                                             "--delivery-timeout", "60"))
    _step("fund", db, NOW, "fund", "--trade-id", "trd_1", "--command-id", "c2")
    _step("tick", db, LATER, "tick")
    _print_ledger(db, LATER)
    return _print_audit(db, LATER)


_SCENARIOS = {
    "success": scenario_success,
    "dispute-refund": scenario_dispute_refund,
    "dispute-split": scenario_dispute_split,
    "timeout": scenario_timeout,
}


def run_scenarios(name: str = "all") -> int:
    names = list(_SCENARIOS) if name == "all" else [name]
    with tempfile.TemporaryDirectory(prefix="agent-deal-demo-") as tmpdir:
        tmp = Path(tmpdir)
        healthy = True
        for scenario in names:
            healthy = _SCENARIOS[scenario](tmp) and healthy
            print()
    return 0 if healthy else 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-deal-demo")
    parser.add_argument("--scenario", choices=[*_SCENARIOS, "all"], default="all")
    args = parser.parse_args(argv)
    return run_scenarios(args.scenario)
