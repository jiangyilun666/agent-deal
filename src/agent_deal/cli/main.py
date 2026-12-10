"""The agent-deal command-line interface.

A thin shell over :class:`agent_deal.engine.TradeEngine`: it parses arguments,
derives the acting party from the trade state, delegates every write to the
engine, and formats the result as human text or a single JSON envelope.  No
guard, contract check or ledger movement is reimplemented here.

JSON envelope (byte-stable, produced by :func:`agent_deal.canonical_json`):

    {"command": "...", "data": ..., "error": null, "ok": true}

Exit codes: 0 ok, 2 guard rejection, 3 integrity, 4 idempotency conflict,
5 concurrency, 6 predicate infrastructure error, 10 any other ``AgentDealError``.
Anything that is *not* an ``AgentDealError`` is left to the interpreter (a bug,
not a user mistake).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from agent_deal.anchor import export_anchor, verify_anchor_file
from agent_deal.canonical import canonical_json
from agent_deal.clock import Clock, FakeClock, SystemClock
from agent_deal.demo_keys import ARBITER_DID, TIMEOUT_ACTOR, demo_signers
from agent_deal.engine import TickResult, TradeEngine, repair_ledger_from_events
from agent_deal.errors import (
    AgentDealError,
    CommandRejectedError,
    ConcurrencyError,
    EvidenceIntegrityError,
    EvidenceStoreError,
    GuardViolation,
    IdempotencyConflict,
    LedgerIdempotencyConflict,
    PredicateInfrastructureError,
    SecurityViolationError,
)
from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import (
    ArbitrationDecided,
    DeliverySubmitted,
    DisputeOpened,
    EvidenceAttached,
    VerificationFailed,
    VerificationPassed,
)
from agent_deal.evidence import EvidenceStore
from agent_deal.hashing import sha256_hex
from agent_deal.ids import DeterministicIdGenerator, EventIdGenerator, Uuid7EventIdGenerator
from agent_deal.ledger import LedgerTxn, MockLedger, ReconcileReport
from agent_deal.models import (
    DID,
    Actor,
    Amount,
    ArbitrationAction,
    ArtifactRef,
    Delivery,
    PolicyRef,
    Role,
    TradeTerms,
    TradeView,
    format_event_time,
    parse_event_time,
)
from agent_deal.policies import (
    AlwaysFailPredicate,
    AlwaysPassPredicate,
    ArbitrationDecision,
    FixedArbiter,
    ManifestHashPredicate,
    ManualArbiter,
    PolicyRegistry,
    TestReportPredicate,
)
from agent_deal.store import SqliteStore

EXIT_OK = 0
EXIT_REJECTED = 2
EXIT_INTEGRITY = 3
EXIT_IDEMPOTENCY = 4
EXIT_CONCURRENCY = 5
EXIT_INFRASTRUCTURE = 6
EXIT_UNCLASSIFIED = 10

_ARBITER = Actor(Role.ARBITER, DID.parse(ARBITER_DID))

#: Window defaults (seconds): dispute 24h, delivery 24h, verification 72h, settlement 72h.
DEFAULT_DISPUTE_WINDOW = 86400
DEFAULT_DELIVERY_TIMEOUT = 86400
DEFAULT_VERIFICATION_TIMEOUT = 259200
DEFAULT_SETTLEMENT_TIMEOUT = 259200
DEFAULT_ARBITRATION_TIMEOUT = 259200

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


@dataclass
class _Components:
    engine: TradeEngine
    store: SqliteStore
    ledger: MockLedger
    evidence_store: EvidenceStore
    registry: PolicyRegistry
    clock: Clock


def _build_registry(evidence_store: EvidenceStore) -> PolicyRegistry:
    registry = PolicyRegistry()
    registry.register("always.pass", "1.0.0", lambda: AlwaysPassPredicate())
    registry.register("always.fail", "1.0.0", lambda: AlwaysFailPredicate())
    registry.register("tests.report", "1.0.0", lambda: TestReportPredicate(evidence_store))
    registry.register("manifest.hash", "1.0.0", lambda: ManifestHashPredicate(evidence_store))
    registry.register("fixed.refund", "1.0.0", lambda: FixedArbiter(ArbitrationAction.REFUND))
    registry.register("fixed.release", "1.0.0", lambda: FixedArbiter(ArbitrationAction.RELEASE))
    registry.register(
        "fixed.split",
        "1.0.0",
        lambda: FixedArbiter(ArbitrationAction.SPLIT, seller_bps=5000),
    )
    registry.register("manual", "1.0.0", lambda: ManualArbiter())
    return registry


def _event_count(db: str) -> int:
    """How many events already exist in ``db`` (0 if absent or not migrated)."""
    if not Path(db).exists():
        return 0
    conn = sqlite3.connect(db)
    try:
        has_table = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='table' AND name='events'"
        ).fetchone()[0]
        if not has_table:
            return 0
        return int(conn.execute("SELECT COUNT(*) FROM events").fetchone()[0])
    finally:
        conn.close()


def _build(args: argparse.Namespace) -> _Components:
    if args.clock == "fake":
        clock: Clock = FakeClock(args.now) if args.now is not None else FakeClock()
        # Resume the deterministic id counter after whatever is already stored,
        # so reopening the database in a new process cannot re-mint an id.
        store_ids: EventIdGenerator = DeterministicIdGenerator(start=_event_count(args.db))
        engine_ids: EventIdGenerator = DeterministicIdGenerator()
    else:
        clock = SystemClock()
        store_ids = Uuid7EventIdGenerator()
        engine_ids = Uuid7EventIdGenerator()
    store = SqliteStore(args.db, clock=clock, id_generator=store_ids)
    ledger = MockLedger(clock=clock)
    # MockLedger is in-memory and does not survive a process boundary, so rebuild
    # it from the event log before every command (the same recovery path `audit`
    # uses).  Without this, `fund`'s reserve would vanish before `settle` runs.
    for trade_id in store.list_trades():
        repair_ledger_from_events(store.load_events(trade_id), ledger)
    evidence_store = EvidenceStore(Path(args.db).with_suffix(".evidence"), clock=clock, index=store)
    registry = _build_registry(evidence_store)
    engine = TradeEngine(
        store,
        ledger,
        evidence_store,
        registry,
        clock,
        engine_ids,
        signers=demo_signers(),
        timeout_actor=TIMEOUT_ACTOR,
    )
    return _Components(engine, store, ledger, evidence_store, registry, clock)


# -- output helpers -------------------------------------------------------


def _emit(args: argparse.Namespace, command: str, data: object, human: str) -> None:
    if args.json:
        envelope = {"ok": True, "command": command, "data": data, "error": None}
        print(canonical_json(envelope).decode("utf-8"))
    else:
        print(human)


def _emit_err(args: argparse.Namespace, command: str, error_type: str, message: str) -> None:
    if args.json:
        envelope = {
            "ok": False,
            "command": command,
            "data": None,
            "error": {"type": error_type, "message": message},
        }
        print(canonical_json(envelope).decode("utf-8"))
    else:
        print(f"error: {message}", file=sys.stderr)


def _view_to_data(view: TradeView) -> dict:
    data = dict(view.projection())
    data["state_hash"] = view.state_hash
    return data


def _txn_to_data(txn: LedgerTxn) -> dict:
    return {
        "txn_id": txn.txn_id,
        "trade_id": txn.trade_id,
        "op": txn.op,
        "amount": txn.amount.to_dict(),
        "account_from": txn.account_from,
        "account_to": txn.account_to,
        "key": txn.key,
        "created_at": format_event_time(txn.created_at),
    }


def _reconcile_to_data(report: ReconcileReport) -> dict:
    return {
        "ok": report.ok,
        "expected_released": report.expected_released,
        "actual_released": report.actual_released,
        "expected_refunded": report.expected_refunded,
        "actual_refunded": report.actual_refunded,
        "mismatches": list(report.mismatches),
    }


def _tick_to_data(results: list[TickResult]) -> list[dict]:
    return [
        {
            "trade_id": r.trade_id,
            "deadline_kind": r.deadline_kind,
            "command_id": r.command_id,
            "triggered": r.triggered,
        }
        for r in results
    ]


def _view(store: SqliteStore, trade_id: str) -> TradeView:
    return store.replay(trade_id)


def _buyer(store: SqliteStore, trade_id: str) -> Actor:
    return _view(store, trade_id).buyer


def _seller(store: SqliteStore, trade_id: str) -> Actor:
    return _view(store, trade_id).seller


def _policy_ref(text: str) -> PolicyRef:
    name, sep, version = text.partition(":")
    if not sep or not name or not version:
        raise argparse.ArgumentTypeError(f"policy must be NAME:VERSION, got {text!r}")
    return PolicyRef(name, version, {})


def _did(text: str) -> DID:
    try:
        return DID.parse(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def _iso_datetime(text: str) -> object:
    try:
        return parse_event_time(text)
    except (ValueError, TypeError) as exc:
        raise argparse.ArgumentTypeError(f"invalid timestamp: {exc}") from exc


def _artifact_hash(text: str) -> str:
    if not _HEX64.match(text):
        raise argparse.ArgumentTypeError(f"artifact hash must be 64 lowercase hex, got {text!r}")
    return text


def _artifact_digest(args: argparse.Namespace) -> tuple[str, int]:
    """Return ``(sha256_hex, size_bytes)`` from --artifact-file or --artifact-hash."""
    if args.artifact_file is not None:
        hasher = hashlib.sha256()
        size = 0
        with open(args.artifact_file, "rb") as fh:
            for chunk in iter(lambda: fh.read(8192), b""):
                hasher.update(chunk)
                size += len(chunk)
        return hasher.hexdigest(), size
    return args.artifact_hash, 0


# -- write commands -------------------------------------------------------


def _cmd_init(args: argparse.Namespace) -> int:
    c = _build(args)
    version = c.store.schema_version()
    _emit(
        args,
        "init",
        {"user_version": version},
        f"initialized {args.db} at schema version {version}",
    )
    return EXIT_OK


def _cmd_propose(args: argparse.Namespace) -> int:
    c = _build(args)
    buyer = Actor(Role.BUYER, args.buyer)
    seller = Actor(Role.SELLER, args.seller)
    terms = TradeTerms(
        title=f"trade {args.trade_id}",
        amount=Amount(args.amount, args.currency),
        dispute_window=timedelta(seconds=args.dispute_window),
        verification_timeout=timedelta(seconds=args.verification_timeout),
        settlement_timeout=timedelta(seconds=args.settlement_timeout),
        arbitration_timeout=timedelta(seconds=DEFAULT_ARBITRATION_TIMEOUT),
        verification_policy=args.verification_policy,
        arbitration_policy=args.arbitration_policy,
        artifact_hash=args.artifact_hash,
        delivery_deadline=c.clock.now() + timedelta(seconds=args.delivery_timeout),
    )
    view = c.engine.propose(trade_id=args.trade_id, buyer=buyer, seller=seller, terms=terms)
    _emit(
        args,
        "propose",
        {"trade_id": args.trade_id, "status": view.status.value},
        f"proposed {args.trade_id} -> {view.status.value}",
    )
    return EXIT_OK


def _cmd_fund(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.engine.fund(
        trade_id=args.trade_id, actor=_buyer(c.store, args.trade_id), command_id=args.command_id
    )
    _emit(args, "fund", _view_to_data(view), f"funded {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_deliver(args: argparse.Namespace) -> int:
    if args.artifact_file is None and args.artifact_hash is None:
        raise CommandRejectedError(
            GuardViolation("deliver requires --artifact-file or --artifact-hash")
        )
    c = _build(args)
    artifact_sha, size = _artifact_digest(args)
    delivery = Delivery(
        delivery_id=args.delivery_id,
        summary=f"delivery {args.delivery_id}",
        artifacts=(ArtifactRef(f"delivery/{args.delivery_id}", artifact_sha, size),),
        manifest_sha256=artifact_sha,
        evidence_refs=(),
        submitted_at=c.clock.now(),
    )
    view = c.engine.deliver(
        trade_id=args.trade_id,
        actor=_seller(c.store, args.trade_id),
        delivery=delivery,
        command_id=args.command_id,
    )
    _emit(args, "deliver", _view_to_data(view), f"delivered {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_evidence_add(args: argparse.Namespace) -> int:
    c = _build(args)
    if args.file is not None:
        data = Path(args.file).read_bytes()
    else:
        data = sys.stdin.buffer.read()
    actor = (_seller if args.party == "seller" else _buyer)(c.store, args.trade_id)
    view = c.engine.attach_evidence(
        trade_id=args.trade_id,
        actor=actor,
        data=data,
        kind=args.kind,
        media_type=args.media_type,
        command_id=args.command_id,
    )
    _emit(
        args,
        "evidence",
        {
            "trade_id": args.trade_id,
            "kind": args.kind,
            "sha256": sha256_hex(data),
            "status": view.status.value,
        },
        f"attached {args.kind} evidence to {args.trade_id}",
    )
    return EXIT_OK


def _cmd_verify(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.engine.verify(
        trade_id=args.trade_id, actor=_buyer(c.store, args.trade_id), command_id=args.command_id
    )
    _emit(args, "verify", _view_to_data(view), f"verified {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_dispute(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.engine.dispute(
        trade_id=args.trade_id,
        actor=_buyer(c.store, args.trade_id),
        reason_code="manual",
        claim=args.reason,
        command_id=args.command_id,
    )
    _emit(args, "dispute", _view_to_data(view), f"disputed {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_arbitrate(args: argparse.Namespace) -> int:
    c = _build(args)
    action = ArbitrationAction(args.action)
    seller_bps = args.seller_bps if action is ArbitrationAction.SPLIT else None
    decision = ArbitrationDecision(
        action=action, seller_bps=seller_bps, reason=f"cli:{action.value}"
    )
    view = c.engine.arbitrate(
        trade_id=args.trade_id,
        actor=_ARBITER,
        command_id=args.command_id,
        decision=decision,
    )
    _emit(
        args, "arbitrate", _view_to_data(view), f"arbitrated {args.trade_id} -> {view.status.value}"
    )
    return EXIT_OK


def _cmd_settle(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.engine.settle(
        trade_id=args.trade_id, actor=_buyer(c.store, args.trade_id), command_id=args.command_id
    )
    _emit(args, "settle", _view_to_data(view), f"settled {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_cancel(args: argparse.Namespace) -> int:
    c = _build(args)
    consent = tuple(args.consent.split(",")) if args.consent else None
    view = c.engine.cancel(
        trade_id=args.trade_id,
        actor=_buyer(c.store, args.trade_id),
        reason=args.reason,
        consent=consent,
        command_id=args.command_id,
    )
    _emit(args, "cancel", _view_to_data(view), f"cancelled {args.trade_id} -> {view.status.value}")
    return EXIT_OK


def _cmd_tick(args: argparse.Namespace) -> int:
    c = _build(args)
    results = c.engine.tick()
    human = "\n".join(f"{r.trade_id} {r.deadline_kind} {r.command_id}" for r in results)
    human = human or "(none due)"
    _emit(args, "tick", _tick_to_data(results), human)
    return EXIT_OK


# -- read commands --------------------------------------------------------


def _cmd_show(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.store.replay(args.trade_id)
    human = (
        f"trade {view.trade_id} status={view.status.value} version={view.version}\n"
        f"  reserved={view.reserved_minor} released={view.released_minor}"
        f"  refunded={view.refunded_minor}\n"
        f"  outcome={view.outcome or '-'} state_hash={view.state_hash}"
    )
    _emit(args, "show", _view_to_data(view), human)
    return EXIT_OK


def _cmd_timeline(args: argparse.Namespace) -> int:
    c = _build(args)
    events = c.store.load_events(args.trade_id)
    human = (
        "\n".join(
            f"{e.seq:3d} {e.event_type:<22} {e.actor.agent_id} {format_event_time(e.created_at)}"
            for e in events
        )
        or "(empty)"
    )
    _emit(args, "timeline", [e.to_dict() for e in events], human)
    return EXIT_OK


def _cmd_ledger(args: argparse.Namespace) -> int:
    c = _build(args)
    view = c.store.replay(args.trade_id)
    entries = c.ledger.entries(args.trade_id)
    report = c.ledger.reconcile(args.trade_id, view)
    data = {"entries": [_txn_to_data(t) for t in entries], "reconcile": _reconcile_to_data(report)}
    human = (
        "\n".join(
            f"{t.txn_id} {t.op} {t.amount.minor} {t.amount.currency}"
            f" {t.account_from}->{t.account_to}"
            for t in entries
        )
        or "(no entries)"
    )
    human += f"\nreconcile_ok={report.ok}"
    _emit(args, "ledger", data, human)
    return EXIT_OK


def _audit_trade(c: _Components, trade_id: str) -> dict:
    """Audit one trade: chain, evidence and ledger.

    ``ledger_ok`` is the AND of two independent checks: (the ledger rebuilt
    from the event stream with ``repair_ledger_from_events`` matches the real
    ``Ledger``) and (``reconcile`` agrees that the inline event amounts match
    the recorded transactions).  Either check failing makes it ``False``.
    """
    chain = c.store.verify_chain(trade_id)
    events = c.store.load_events(trade_id)

    evidence_ok = True
    evidence_results: list[dict] = []
    for event in events:
        payload = event.payload
        if isinstance(payload, EvidenceAttached):
            try:
                c.evidence_store.verify_digest(payload.sha256)
                evidence_results.append({"sha256": payload.sha256, "ok": True})
            except EvidenceStoreError as exc:
                evidence_ok = False
                evidence_results.append({"sha256": payload.sha256, "ok": False, "error": str(exc)})

    repaired = MockLedger(clock=c.clock)
    repair_ledger_from_events(events, repaired)
    ledger_repaired_ok = repaired.entries(trade_id) == c.ledger.entries(trade_id)
    view = c.store.replay(trade_id)
    reconcile = c.ledger.reconcile(trade_id, view)
    ledger_ok = ledger_repaired_ok and reconcile.ok

    return {
        "trade_id": trade_id,
        "chain_ok": chain.ok,
        "evidence_ok": evidence_ok,
        "ledger_ok": ledger_ok,
        "ok": chain.ok and evidence_ok and ledger_ok,
        "chain_broken_at": chain.broken_at_seq,
        "chain_reason": chain.reason,
        "evidence": evidence_results,
        "reconcile": _reconcile_to_data(reconcile),
    }


def _cmd_audit(args: argparse.Namespace) -> int:
    c = _build(args)
    trade_ids = c.store.list_trades() if args.all else [args.trade_id]
    reports = [_audit_trade(c, trade_id) for trade_id in trade_ids]
    healthy = sum(1 for report in reports if report["ok"])
    overall = healthy == len(reports)
    if args.all:
        data = {
            "trades": reports,
            "total": len(reports),
            "healthy": healthy,
            "anomalies": len(reports) - healthy,
            "ok": overall,
        }
        lines = [
            f"{r['trade_id']}: chain_ok={r['chain_ok']} evidence_ok={r['evidence_ok']} "
            f"ledger_ok={r['ledger_ok']}"
            for r in reports
        ]
        anomalous = len(reports) - healthy
        lines.append(f"{len(reports)} trades, {healthy} healthy, {anomalous} anomalous")
        human = "\n".join(lines)
    else:
        data = reports[0]
        human = (
            f"chain_ok={reports[0]['chain_ok']} evidence_ok={reports[0]['evidence_ok']} "
            f"ledger_ok={reports[0]['ledger_ok']}"
        )
    _emit(args, "audit", data, human)
    return EXIT_OK if overall else EXIT_INTEGRITY


def _build_report(view: TradeView, events: list[TradeEvent]) -> list[dict]:
    currency = view.terms.amount.currency
    escrow = view.reserved_minor - view.released_minor - view.refunded_minor
    manifest = None
    n_artifacts = 0
    verification = None
    decided_by = None
    dispute_deadline = None
    for event in events:
        payload = event.payload
        if isinstance(payload, DeliverySubmitted):
            manifest = payload.manifest_sha256
            n_artifacts = len(payload.artifacts)
        elif isinstance(payload, VerificationPassed):
            verification = "passed"
        elif isinstance(payload, VerificationFailed):
            verification = f"failed: {payload.reason}"
        elif isinstance(payload, DisputeOpened):
            dispute_deadline = format_event_time(payload.deadline)
        elif isinstance(payload, ArbitrationDecided):
            decided_by = payload.decided_by
    return [
        {
            "dimension": "状态归属",
            "without": "三方各记一份，谁最新没人知道",
            "with": f"唯一事件流，当前状态 {view.status.value}",
        },
        {
            "dimension": "版本是哪个",
            "without": "附件命名 final_v3.zip",
            "with": f"manifest {manifest}（{n_artifacts} 个 artifact）" if manifest else "未交付",
        },
        {"dimension": "测试过没过", "without": "卖方口头说过了", "with": verification or "未验证"},
        {
            "dimension": "钱在哪",
            "without": "悬在通道里，靠人肉对账",
            "with": f"escrow {escrow} {currency}",
        },
        {
            "dimension": "争议何时截止",
            "without": "没有截止，无限期拖",
            "with": dispute_deadline or "无争议",
        },
        {"dimension": "谁裁决", "without": "谁声音大谁赢", "with": decided_by or "无裁决"},
        {
            "dimension": "事后复盘",
            "without": "聊天记录翻不到",
            "with": f"{view.version} 个事件，state_hash {view.state_hash[:16]}…",
        },
    ]


def _report_data(c: _Components, trade_id: str) -> dict:
    view = c.store.replay(trade_id)
    events = c.store.load_events(trade_id)
    entries = c.ledger.entries(trade_id)
    reconcile = c.ledger.reconcile(trade_id, view)
    return {
        "trade_id": trade_id,
        "view": _view_to_data(view),
        "timeline": [e.to_dict() for e in events],
        "ledger": [_txn_to_data(t) for t in entries],
        "reconcile": _reconcile_to_data(reconcile),
        "comparison": _build_report(view, events),
    }


def _report_markdown(data: dict) -> str:
    view = data["view"]
    amount = view["terms"]["amount"]
    lines = [
        f"# Trade {view['trade_id']}",
        "",
        "## 摘要",
        "",
        "| 字段 | 值 |",
        "|---|---|",
        f"| 状态 | {view['status']} |",
        f"| 版本 | {view['version']} |",
        f"| 金额 | {amount['minor']} {amount['currency']} |",
        f"| 状态哈希 | {view['state_hash']} |",
        "",
        "## 状态时间线",
        "",
        "| seq | 事件 | actor | 时间 |",
        "|---|---|---|---|",
    ]
    for event in data["timeline"]:
        lines.append(
            f"| {event['seq']} | {event['event_type']} | {event['actor']['did']} "
            f"| {event['created_at']} |"
        )
    lines += [
        "",
        "## 账本流水",
        "",
        "| txn | op | 金额 | from -> to |",
        "|---|---|---|---|",
    ]
    for txn in data["ledger"]:
        txn_amount = txn["amount"]
        lines.append(
            f"| {txn['txn_id']} | {txn['op']} | {txn_amount['minor']} {txn_amount['currency']} "
            f"| {txn['account_from']} -> {txn['account_to']} |"
        )
    lines += [
        "",
        "## 没有状态机会卡在哪",
        "",
        "| 环节 | 没有状态机 | 有 agent-deal |",
        "|---|---|---|",
    ]
    for row in data["comparison"]:
        lines.append(f"| {row['dimension']} | {row['without']} | {row['with']} |")
    return "\n".join(lines)


def _cmd_report(args: argparse.Namespace) -> int:
    c = _build(args)
    data = _report_data(c, args.trade_id)
    markdown = _report_markdown(data)
    if args.json or args.format == "json":
        envelope = {"ok": True, "command": "report", "data": data, "error": None}
        print(canonical_json(envelope).decode("utf-8"))
    else:
        print(markdown)
    return EXIT_OK


def _cmd_policies(args: argparse.Namespace) -> int:
    c = _build(args)
    items = c.registry.list()
    data = [{"name": name, "version": version} for name, version in items]
    human = "\n".join(f"{name}@{version}" for name, version in items)
    _emit(args, "policies", data, human)
    return EXIT_OK


def _cmd_demo(args: argparse.Namespace) -> int:
    from agent_deal.demo import run_scenarios

    return run_scenarios(args.scenario)


# -- anchor commands ------------------------------------------------------


def _anchor_failed(args: argparse.Namespace, reason: str) -> int:
    """Report a failed anchor verification: ``FAILED`` or a JSON error envelope."""
    if args.json:
        _emit_err(args, "anchor verify", "AnchorVerificationError", reason)
    else:
        print(f"FAILED: {reason}", file=sys.stderr)
    return EXIT_INTEGRITY


def _cmd_anchor_export(args: argparse.Namespace) -> int:
    c = _build(args)
    signer_did = args.signer_did or ARBITER_DID
    signer = demo_signers().get(signer_did)
    if signer is None:
        raise CommandRejectedError(
            GuardViolation(f"unknown anchor signer {signer_did!r}: not in demo_signers()")
        )
    events = c.store.load_events(args.trade_id)
    if not events:
        raise CommandRejectedError(
            GuardViolation(f"trade {args.trade_id!r} has no events to anchor")
        )
    anchor = export_anchor(
        args.trade_id, events, signer=signer, timestamp=format_event_time(c.clock.now())
    )
    # Deterministic artefact: sorted keys, two-space indent, one trailing newline.
    text = json.dumps(anchor, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    output = Path(args.output)
    try:
        output.write_text(text, encoding="utf-8")
    except OSError as exc:
        raise CommandRejectedError(
            GuardViolation(f"cannot write anchor file {output}: {exc}")
        ) from exc

    sth = anchor["sth"]
    data = {
        "schema": anchor["schema"],
        "trade_id": anchor["trade_id"],
        "exported_at": anchor["exported_at"],
        "tree_size": anchor["tree_size"],
        "merkle_root": anchor["merkle_root"],
        "signer_did": sth["signer_did"],
        "output": str(output),
    }
    human = (
        f"anchored {anchor['trade_id']}: tree_size={anchor['tree_size']}\n"
        f"  merkle_root={anchor['merkle_root']}\n"
        f"  signer_did={sth['signer_did']}\n"
        f"  output={output}"
    )
    _emit(args, "anchor export", data, human)
    return EXIT_OK


def _cmd_anchor_verify(args: argparse.Namespace) -> int:
    """Verify an anchor file offline -- no ``--db``, no store, no network."""
    path = Path(args.file)
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        return _anchor_failed(args, f"cannot read {path}: {exc}")
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        return _anchor_failed(args, f"invalid_json:{exc.msg} (line {exc.lineno})")
    if not isinstance(document, dict):
        return _anchor_failed(args, "anchor_not_a_mapping")

    report = verify_anchor_file(document)
    if not report["ok"]:
        return _anchor_failed(args, str(report["reason"]))

    data = {
        "ok": True,
        "reason": report["reason"],
        "trade_id": report["trade_id"],
        "tree_size": report["tree_size"],
        "merkle_root": report["merkle_root"],
        "signer_did": report["signer_did"],
        "file": str(path),
    }
    human = (
        f"OK: anchor verified (trade {report['trade_id']}, "
        f"tree_size={report['tree_size']})\n"
        f"  merkle_root={report['merkle_root']}\n"
        f"  signer_did={report['signer_did']}\n"
        f"  reason={report['reason']}"
    )
    _emit(args, "anchor verify", data, human)
    return EXIT_OK


# -- parser ---------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agent-deal", description="agent-to-agent escrow state machine"
    )
    parser.add_argument("--db", required=False, default=None, help="SQLite database path")
    parser.add_argument("--clock", choices=["real", "fake"], default="real")
    parser.add_argument("--now", type=_iso_datetime, help="ISO timestamp (--clock fake only)")
    parser.add_argument("--json", action="store_true", help="emit a JSON envelope")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init").set_defaults(handler=_cmd_init)

    p = sub.add_parser("propose")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--buyer", type=_did, required=True)
    p.add_argument("--seller", type=_did, required=True)
    p.add_argument("--amount", type=int, required=True)
    p.add_argument("--currency", required=True)
    p.add_argument("--verification-policy", type=_policy_ref, required=True)
    p.add_argument("--arbitration-policy", type=_policy_ref, required=True)
    p.add_argument("--artifact-hash", default=None)
    p.add_argument("--dispute-window", type=int, default=DEFAULT_DISPUTE_WINDOW)
    p.add_argument("--delivery-timeout", type=int, default=DEFAULT_DELIVERY_TIMEOUT)
    p.add_argument("--verification-timeout", type=int, default=DEFAULT_VERIFICATION_TIMEOUT)
    p.add_argument("--settlement-timeout", type=int, default=DEFAULT_SETTLEMENT_TIMEOUT)
    p.set_defaults(handler=_cmd_propose)

    for name in ("fund", "verify", "settle"):
        sp = sub.add_parser(name)
        sp.add_argument("--trade-id", required=True)
        sp.add_argument("--command-id", default=None)
        handlers = {"fund": _cmd_fund, "verify": _cmd_verify, "settle": _cmd_settle}
        sp.set_defaults(handler=handlers[name])

    p = sub.add_parser("deliver")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--delivery-id", required=True)
    artifacts = p.add_mutually_exclusive_group()
    artifacts.add_argument("--artifact-file")
    artifacts.add_argument("--artifact-hash", type=_artifact_hash)
    p.add_argument("--command-id", default=None)
    p.set_defaults(handler=_cmd_deliver)

    p = sub.add_parser("evidence")
    evidence_sub = p.add_subparsers(dest="evidence_action", required=True)
    ep = evidence_sub.add_parser("add")
    ep.add_argument("--trade-id", required=True)
    ep.add_argument("--kind", required=True)
    ep.add_argument("--media-type", default=None)
    group = ep.add_mutually_exclusive_group(required=True)
    group.add_argument("--file")
    group.add_argument("--stdin", action="store_true")
    ep.add_argument("--party", choices=["buyer", "seller"], default="buyer")
    ep.add_argument("--command-id", default=None)
    ep.set_defaults(handler=_cmd_evidence_add)

    p = sub.add_parser("dispute")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--command-id", default=None)
    p.set_defaults(handler=_cmd_dispute)

    p = sub.add_parser("arbitrate")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--action", choices=["release", "refund", "split"], required=True)
    p.add_argument("--seller-bps", type=int, default=None)
    p.add_argument("--command-id", default=None)
    p.set_defaults(handler=_cmd_arbitrate)

    p = sub.add_parser("cancel")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--reason", required=True)
    p.add_argument("--consent", default=None)
    p.add_argument("--command-id", default=None)
    p.set_defaults(handler=_cmd_cancel)

    sub.add_parser("tick").set_defaults(handler=_cmd_tick)

    for name in ("show", "timeline", "ledger"):
        sp = sub.add_parser(name)
        sp.add_argument("--trade-id", required=True)
        sp.set_defaults(
            handler={"show": _cmd_show, "timeline": _cmd_timeline, "ledger": _cmd_ledger}[name]
        )

    p = sub.add_parser("audit")
    audit_target = p.add_mutually_exclusive_group(required=True)
    audit_target.add_argument("--trade-id")
    audit_target.add_argument("--all", action="store_true")
    p.set_defaults(handler=_cmd_audit)

    p = sub.add_parser("report")
    p.add_argument("--trade-id", required=True)
    p.add_argument("--format", choices=["markdown", "json"], default="markdown")
    p.set_defaults(handler=_cmd_report)

    p = sub.add_parser("policies")
    p.add_argument("action", nargs="?", default="list", choices=["list"])
    p.set_defaults(handler=_cmd_policies)

    p = sub.add_parser("demo")
    p.add_argument("--scenario",
                   choices=["success", "dispute-refund", "dispute-split", "timeout", "all"],
                   default="all")
    p.set_defaults(handler=_cmd_demo)

    p = sub.add_parser("anchor")
    anchor_sub = p.add_subparsers(dest="anchor_action", required=True)
    ap = anchor_sub.add_parser("export")
    ap.add_argument("--trade-id", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--signer-did", default=None)
    ap.set_defaults(handler=_cmd_anchor_export)
    ap = anchor_sub.add_parser("verify")
    ap.add_argument("--file", required=True)
    ap.set_defaults(handler=_cmd_anchor_verify)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.clock == "real" and getattr(args, "now", None) is not None:
        parser.error("--now requires --clock fake")
    # `anchor verify` is a pure offline check of a file, so it must work with no
    # database configured at all (that is the point of the anchor).
    offline = args.command == "anchor" and getattr(args, "anchor_action", None) == "verify"
    if args.command != "demo" and not offline and not args.db:
        parser.error("--db is required")

    try:
        return args.handler(args)
    except CommandRejectedError as exc:
        _emit_err(args, args.command, "CommandRejectedError", str(exc))
        return EXIT_REJECTED
    except SecurityViolationError as exc:
        _emit_err(args, args.command, "SecurityViolationError", str(exc))
        return EXIT_REJECTED
    except PredicateInfrastructureError as exc:
        _emit_err(args, args.command, "PredicateInfrastructureError", str(exc))
        return EXIT_INFRASTRUCTURE
    except ConcurrencyError as exc:
        _emit_err(args, args.command, "ConcurrencyError", str(exc))
        return EXIT_CONCURRENCY
    except (IdempotencyConflict, LedgerIdempotencyConflict) as exc:
        _emit_err(args, args.command, "IdempotencyConflict", str(exc))
        return EXIT_IDEMPOTENCY
    except EvidenceIntegrityError as exc:
        _emit_err(args, args.command, "EvidenceIntegrityError", str(exc))
        return EXIT_INTEGRITY
    except AgentDealError as exc:
        _emit_err(args, args.command, type(exc).__name__, str(exc))
        return EXIT_UNCLASSIFIED
