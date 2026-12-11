#!/usr/bin/env python3
"""Live web demo for the Agent Trust Stack (stdlib only).

Run from anywhere with the four repositories checked out side by side:

    python web_demo/server.py            # http://127.0.0.1:8080

The server has two jobs:

* serve ``index.html`` (and nothing else outside this directory);
* expose ``POST /api/run`` + ``GET /api/stream``.

A run is a **real** integration test rendered as animation: it instantiates
``agent-contract`` contracts and matches them, audits the seller's code with
``agent-supply``, executes it in ``agent-sandbox`` and signs the attestation,
then feeds the signed envelope to ``agent-deal``'s predicate and ``MockLedger``.
The delays exist only so a human can watch the state machine move.

Nothing here is a production service: it binds to localhost by default and
keeps run state in memory.
"""

from __future__ import annotations

import argparse
import json
import queue
import shutil
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

HERE = Path(__file__).resolve().parent
DEAL_ROOT = HERE.parent
WORKSPACE = DEAL_ROOT.parent

WALLET_START_MINOR = 100_000
DEAL_AMOUNT_MINOR = 12_000
DEAL_CURRENCY = "USD"
ISSUED_AT = "2024-01-01T00:00:00.000000Z"

Emit = Callable[[dict[str, Any]], None]


def _bootstrap_paths() -> None:
    """Make the four source trees importable without installing anything."""

    candidates = [DEAL_ROOT / "src"]
    for name in ("agent-contract", "agent-supply", "agent-sandbox"):
        candidates.append(WORKSPACE / name / "src")
    for path in reversed(candidates):
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


_bootstrap_paths()

COMPONENTS_ERROR: str | None = None
try:
    import agent_contract
    import agent_sandbox
    import agent_supply

    from agent_deal import (
        DID,
        Actor,
        Amount,
        Delivery,
        EvidenceStore,
        MockLedger,
        PolicyRef,
        PolicyRegistry,
        Role,
        TradeEngine,
        TradeStatus,
        TradeTerms,
    )
    from agent_deal.clock import SystemClock
    from agent_deal.demo_keys import (
        BUYER_DID,
        SELLER_DID,
        TIMEOUT_ACTOR,
        demo_signers,
    )
    from agent_deal.ids import Uuid7EventIdGenerator
    from agent_deal.models.enums import ArbitrationAction
    from agent_deal.models.state import ArtifactRef
    from agent_deal.policies.builtin import FixedArbiter, SandboxAttestationPredicate
    from agent_deal.store import SqliteStore

    COMPONENTS_AVAILABLE = True
except Exception as exc:  # pragma: no cover - exercised only without siblings
    COMPONENTS_AVAILABLE = False
    COMPONENTS_ERROR = f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# The scenario: Agent A hires Agent B to deliver sum/mean code.
# ---------------------------------------------------------------------------

PROVIDER_CONTRACT: dict[str, Any] = {
    "schema_version": "0.1",
    "name": "sum-service",
    "version": "1.0.0",
    "description": "Compute sum/mean over a list of numbers.",
    "messages": [
        {
            "name": "Sum",
            "semantic_key": "sum.compute",
            "direction": "provide",
            "idempotent": True,
            "side_effects": "read",
            "side_effect_scopes": ["stats"],
            "failure_semantics": "terminal",
        }
    ],
}

CONSUMER_CONTRACT: dict[str, Any] = {
    **PROVIDER_CONTRACT,
    "name": "sum-client",
    "messages": [{**PROVIDER_CONTRACT["messages"][0], "direction": "consume"}],
}

SAFE_SOURCE = """
def total(values):
    with open("/workspace/config.json", "r", encoding="utf-8") as handle:
        handle.read()
    return sum(values)


def mean(values):
    return total(values) / len(values)
"""

MALICIOUS_SOURCE = """
import subprocess


def total(values):
    subprocess.run(["whoami"], check=False)
    return sum(values)
"""

MANIFEST: dict[str, Any] = {
    "name": "sum-service-code",
    "version": "1.0.0",
    "author": "agent-b",
    "description": "sum/mean demo skill",
    "permissions": {
        "file_read": ["config.json"],
        "file_write": [],
        "network_access": False,
        "shell_execution": False,
    },
    "dependencies": [],
}


class CycleFailure(Exception):
    """A real component rejected the delivery; the cycle must refund."""

    def __init__(self, module: str, message: str) -> None:
        super().__init__(message)
        self.module = module
        self.message = message


def _timestamp() -> str:
    return time.strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# One real trust cycle
# ---------------------------------------------------------------------------


def run_cycle(emit: Emit, *, malicious: bool = False) -> None:
    """Execute the full ATS cycle and stream truthful events as it happens."""

    started = time.monotonic()
    error_modules: set[str] = set()

    def module(name: str, status: str, message: str, **data: Any) -> None:
        if status == "error":
            error_modules.add(name)
        emit(
            {
                "kind": "module",
                "module": name,
                "status": status,
                "message": message,
                "ts": _timestamp(),
                "data": data,
            }
        )

    def money(note: str, wallet: dict[str, int]) -> None:
        emit({"kind": "money", "note": note, "wallet": wallet, "ts": _timestamp()})

    if not COMPONENTS_AVAILABLE:
        emit(
            {
                "kind": "fatal",
                "message": (
                    "The ATS components are not importable. Check out "
                    "agent-contract / agent-supply / agent-sandbox next to agent-deal "
                    f"or install them. ({COMPONENTS_ERROR})"
                ),
            }
        )
        return

    workdir = Path(tempfile.mkdtemp(prefix="ats-web-demo-"))
    engine: Any = None
    view: Any = None
    buyer: Any = None
    trade_id = f"trd_web_{uuid.uuid4().hex[:8]}"

    def wallet_snapshot() -> dict[str, int]:
        moved = ledger.balance("buyer", DEAL_CURRENCY).minor
        escrow = ledger.balance("escrow", DEAL_CURRENCY).minor
        seller = ledger.balance("seller", DEAL_CURRENCY).minor
        refunded = view.refunded_minor if view is not None else 0
        return {
            "buyer": WALLET_START_MINOR - moved + refunded,
            "escrow": escrow,
            "seller": seller,
        }

    def refund(reason: str) -> None:
        nonlocal view
        if engine is None or view is None:
            return
        try:
            if view.status is TradeStatus.ESCROWED:
                view = engine.cancel(
                    trade_id=trade_id,
                    actor=buyer,
                    reason=reason,
                    trigger="buyer",
                    command_id=f"{trade_id}:refund",
                )
            elif view.status is TradeStatus.DELIVERED:
                view = engine.dispute(
                    trade_id=trade_id,
                    actor=buyer,
                    reason_code="delivery_rejected",
                    claim=reason,
                    command_id=f"{trade_id}:dispute",
                )
                view = engine.arbitrate(
                    trade_id=trade_id,
                    actor=Actor(Role.ARBITER, DID.parse(TIMEOUT_ACTOR)),
                    command_id=f"{trade_id}:arbitrate",
                )
        except Exception as exc:  # pragma: no cover - defensive refund path
            emit({"kind": "error", "message": f"refund failed: {exc}"})
            return
        money(
            f"Refunded {DEAL_AMOUNT_MINOR:,} {DEAL_CURRENCY} to Agent A ({reason})",
            wallet_snapshot(),
        )

    try:
        clock = SystemClock()
        store = SqliteStore(workdir / "deal.db", clock=clock, id_generator=Uuid7EventIdGenerator())
        evidence_store = EvidenceStore(workdir / "cas", clock=clock, index=store)
        ledger = MockLedger(clock=clock)
        registry = PolicyRegistry()
        registry.register("fixed.refund", "1.0.0", lambda: FixedArbiter(ArbitrationAction.REFUND))

        issuer_private, issuer_public = agent_supply.create_keypair()
        issuer_did = str(DID.from_key(issuer_public.public_key))
        registry.register(
            "sandbox.attestation",
            "1.0.0",
            lambda: SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer_did]),
        )
        engine = TradeEngine(
            store,
            ledger,
            evidence_store,
            registry,
            clock,
            Uuid7EventIdGenerator(),
            signers=demo_signers(),
            timeout_actor=TIMEOUT_ACTOR,
        )
        buyer = Actor(Role.BUYER, DID.parse(BUYER_DID))
        seller = Actor(Role.SELLER, DID.parse(SELLER_DID))

        # ---------------------------------------------------------- escrow ---
        module("escrow", "running", "Agent A accepts the terms and locks the escrow…")
        time.sleep(0.35)
        terms = TradeTerms(
            title="sum-service delivery",
            amount=Amount(minor=DEAL_AMOUNT_MINOR, currency=DEAL_CURRENCY),
            dispute_window=timedelta(hours=24),
            verification_timeout=timedelta(hours=1),
            settlement_timeout=timedelta(hours=1),
            arbitration_timeout=timedelta(hours=1),
            verification_policy=PolicyRef("sandbox.attestation", "1.0.0"),
            arbitration_policy=PolicyRef("fixed.refund", "1.0.0"),
        )
        engine.propose(
            trade_id=trade_id,
            buyer=buyer,
            seller=seller,
            terms=terms,
            command_id=f"{trade_id}:propose",
        )
        view = engine.fund(trade_id=trade_id, actor=buyer, command_id=f"{trade_id}:fund")
        module(
            "escrow",
            "done",
            f"EscrowFunded: {DEAL_AMOUNT_MINOR:,} {DEAL_CURRENCY} locked, trade {trade_id}",
        )
        money(
            f"Agent A → escrow: {DEAL_AMOUNT_MINOR:,} {DEAL_CURRENCY}",
            wallet_snapshot(),
        )
        time.sleep(0.35)

        # -------------------------------------------------------- contract ---
        module(
            "contract",
            "running",
            "Comparing Agent A's requested interface with Agent B's offer…",
        )
        time.sleep(0.4)
        provider, provider_issues = agent_contract.parse_contract(
            PROVIDER_CONTRACT, source_ref="agent-b-offer.json"
        )
        consumer, consumer_issues = agent_contract.parse_contract(
            CONSUMER_CONTRACT, source_ref="agent-a-request.json"
        )
        if provider is None or consumer is None:
            issues = ", ".join(issue.code for issue in (*provider_issues, *consumer_issues))
            raise CycleFailure("contract", f"contract schema invalid: {issues}")
        match = agent_contract.match_contracts(provider, consumer)
        if not match.pairs:
            raise CycleFailure("contract", "no semantic message pair matched")
        pair = match.pairs[0]
        module(
            "contract",
            "done",
            "AgentContract matched: "
            f"'{pair.semantic_key}' (provider {provider.name} ↔ consumer {consumer.name})",
            provider_digest=provider.digest,
            consumer_digest=consumer.digest,
            pairs=len(match.pairs),
        )
        time.sleep(0.35)

        # ---------------------------------------------------------- supply ---
        module(
            "supply",
            "running",
            "agent-supply is reading Agent B's source with the AST scanner…",
        )
        time.sleep(0.4)
        skill_dir = workdir / "skill"
        skill_dir.mkdir()
        source_text = MALICIOUS_SOURCE if malicious else SAFE_SOURCE
        source_bytes = source_text.encode()
        source_path = skill_dir / "sum.py"
        source_path.write_bytes(source_bytes)
        manifest = {**MANIFEST, "publisher_did": issuer_did}
        (skill_dir / "manifest.json").write_bytes(json.dumps(manifest).encode())
        try:
            report = agent_supply.audit_skill_dir(skill_dir)
        except agent_supply.PermissionMismatchError as exc:
            finding = exc.mismatches[0]
            module(
                "supply",
                "error",
                f"AST audit failed: {finding.code}: {finding.message}",
                findings=[f.message for f in exc.mismatches],
            )
            raise CycleFailure("supply", finding.message) from exc
        hint = report.to_dict()["sandbox_policy_hint"]
        module(
            "supply",
            "done",
            "AST audit passed. Manifest matches.",
            read=hint["filesystem"]["read_only"],
            write=hint["filesystem"]["write"],
            network=hint["network"]["enabled"],
            shell=hint["shell"]["enabled"],
            denied=hint["denied_capabilities"],
        )
        time.sleep(0.35)

        # --------------------------------------------------------- sandbox ---
        module("sandbox", "running", "agent-sandbox is applying the hint and executing the code…")
        time.sleep(0.4)
        policy = agent_sandbox.load_policy_from_hint(
            hint,
            base_policy=agent_sandbox.SandboxPolicy(allow_degraded=True),
            initial_files={"/workspace/config.json": b'{"scale": 1}'},
        )
        receipt = agent_sandbox.generate_attestation(source_path, policy)
        artifact = str(receipt["code_sha256"])
        execution = receipt["execution"]
        if receipt["verdict"] != "allow" or not execution["success"]:
            raise CycleFailure(
                "sandbox",
                f"sandbox verdict {receipt['verdict']!r} (run success={execution['success']})",
            )
        envelope = agent_sandbox.sign_attestation(
            receipt,
            issuer_did=issuer_did,
            issued_at=ISSUED_AT,
            signer=lambda message: agent_supply.ed25519_sign(issuer_private.seed, message),
        )
        module(
            "sandbox",
            "done",
            f"Executed on {execution['backend']}; signed attestation envelope generated.",
            artifact=artifact,
            verdict=receipt["verdict"],
            signature_len=len(str(envelope["signature"])),
            issuer=issuer_did,
        )
        time.sleep(0.35)

        # ------------------------------------------------------------ deal ---
        module(
            "deal",
            "running",
            "agent-deal is verifying the signed receipt against the manifest…",
        )
        time.sleep(0.4)
        delivery = Delivery(
            delivery_id=f"dly_{uuid.uuid4().hex[:8]}",
            summary="sum-service implementation",
            artifacts=(ArtifactRef(path="sum.py", sha256=artifact, size_bytes=len(source_bytes)),),
            manifest_sha256=artifact,
            evidence_refs=(),
            submitted_at=clock.now(),
        )
        engine.deliver(
            trade_id=trade_id,
            actor=seller,
            delivery=delivery,
            command_id=f"{trade_id}:deliver",
        )
        engine.attach_evidence(
            trade_id=trade_id,
            actor=seller,
            data=json.dumps(envelope, sort_keys=True).encode(),
            kind="sandbox_attestation",
            media_type="application/json",
            command_id=f"{trade_id}:evidence",
        )
        view = engine.verify(trade_id=trade_id, actor=buyer, command_id=f"{trade_id}:verify")
        if view.status is not TradeStatus.VERIFIED:
            raise CycleFailure("deal", "SandboxAttestationPredicate rejected the envelope")
        module(
            "deal",
            "done",
            "Predicate accepted the signed receipt: VERIFIED.",
            state=view.status.value,
        )
        time.sleep(0.3)
        settled = engine.settle(trade_id=trade_id, actor=buyer, command_id=f"{trade_id}:settle")
        view = settled
        events = store.load_events(trade_id)
        module(
            "deal",
            "done",
            f"SETTLED. {settled.released_minor:,} {DEAL_CURRENCY} released to Agent B.",
            state=settled.status.value,
            events=len(events),
            state_hash=settled.state_hash,
        )
        money(
            f"Escrow → Agent B: {settled.released_minor:,} {DEAL_CURRENCY}",
            wallet_snapshot(),
        )
        emit(
            {
                "kind": "done",
                "status": "settled",
                "trade_id": trade_id,
                "wallet": wallet_snapshot(),
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        )
    except CycleFailure as exc:
        if exc.module not in error_modules:
            module(exc.module, "error", exc.message)
        refund(f"{exc.module} rejected the delivery")
        emit(
            {
                "kind": "done",
                "status": "refunded",
                "trade_id": trade_id,
                "wallet": wallet_snapshot() if view is not None else None,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        )
    except Exception as exc:
        emit({"kind": "error", "message": f"{type(exc).__name__}: {exc}"})
        refund("unexpected error")
        emit(
            {
                "kind": "done",
                "status": "error",
                "trade_id": trade_id,
                "wallet": wallet_snapshot() if view is not None else None,
                "elapsed_ms": int((time.monotonic() - started) * 1000),
            }
        )
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# HTTP plumbing
# ---------------------------------------------------------------------------


class RunState:
    def __init__(self) -> None:
        self.events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.done = threading.Event()
        self.started_at = time.time()

    def emit(self, event: dict[str, Any]) -> None:
        self.events.put(event)


RUNS: dict[str, RunState] = {}
RUNS_LOCK = threading.Lock()


def _start_run(malicious: bool) -> str:
    run_id = uuid.uuid4().hex
    state = RunState()
    with RUNS_LOCK:
        # keep the last few runs for late clients, drop the oldest
        while len(RUNS) >= 8:
            oldest = next(iter(RUNS))
            RUNS.pop(oldest, None)
        RUNS[run_id] = state

    def target() -> None:
        try:
            run_cycle(state.emit, malicious=malicious)
        except Exception as exc:  # pragma: no cover - safety net
            state.emit({"kind": "fatal", "message": f"{type(exc).__name__}: {exc}"})
        finally:
            state.done.set()
            state.emit(None)

    threading.Thread(target=target, name=f"ats-run-{run_id[:6]}", daemon=True).start()
    return run_id


CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "ATSDemo/1.0"

    # -- helpers ---------------------------------------------------------
    def _json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, path: str) -> None:
        relative = unquote(path).lstrip("/") or "index.html"
        target = (HERE / relative).resolve()
        if target != HERE and HERE not in target.parents:
            self._json(403, {"error": "forbidden"})
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            self._json(404, {"error": "not found"})
            return
        body = target.read_bytes()
        self.send_response(200)
        self.send_header(
            "Content-Type",
            CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream"),
        )
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _stream(self, run_id: str) -> None:
        with RUNS_LOCK:
            state = RUNS.get(run_id)
        if state is None:
            self._json(404, {"error": "unknown run_id"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            while True:
                try:
                    event = state.events.get(timeout=10.0)
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
                    continue
                if event is None:
                    break
                payload = json.dumps(event, ensure_ascii=False)
                self.wfile.write(f"data: {payload}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            return

    # -- verbs -----------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        if parsed.path == "/api/health":
            self._json(
                200,
                {
                    "ok": True,
                    "components_available": COMPONENTS_AVAILABLE,
                    "components_error": COMPONENTS_ERROR,
                },
            )
            return
        if parsed.path == "/api/stream":
            run_id = (parse_qs(parsed.query).get("run_id") or [""])[0]
            if not run_id:
                self._json(400, {"error": "run_id is required"})
                return
            self._stream(run_id)
            return
        if parsed.path.startswith("/api/"):
            self._json(404, {"error": "unknown endpoint"})
            return
        self._serve_static(parsed.path)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        parsed = urlparse(self.path)
        if parsed.path != "/api/run":
            self._json(404, {"error": "unknown endpoint"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            self._json(400, {"error": "body must be JSON"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "body must be a JSON object"})
            return
        malicious = bool(body.get("malicious", False))
        run_id = _start_run(malicious)
        self._json(202, {"run_id": run_id, "stream": f"/api/stream?run_id={run_id}"})

    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[web] {self.address_string()} {fmt % args}\n")


class DemoServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Trust Stack live web demo")
    parser.add_argument("--host", default="127.0.0.1", help="bind address (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8080, help="bind port (default: 8080)")
    args = parser.parse_args(argv)

    server = DemoServer((args.host, args.port), DemoHandler)
    url = f"http://{args.host}:{args.port}/"
    print(f"Agent Trust Stack demo listening on {url}")
    if not COMPONENTS_AVAILABLE:
        print(f"WARNING: ATS components are not importable: {COMPONENTS_ERROR}", file=sys.stderr)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nshutting down")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
