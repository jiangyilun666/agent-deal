"""Single-layer integration: an external runner produces the spec envelope.

This demo deliberately does **not** import ``agent_sandbox``.  It simulates an
external execution service that has its own signer and only knows the JSON
contract in ``spec/``.  The envelope it produces is then consumed by
``agent-deal``'s ``sandbox.attestation`` predicate for real settlement.

Run from the agent-deal venv:

    python examples/standalone_attestation_demo.py
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import tempfile
from datetime import timedelta

from agent_deal import (
    DID,
    Actor,
    AlwaysPassPredicate,
    Amount,
    ArtifactRef,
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
from agent_deal.canonical import canonical_json
from agent_deal.clock import SystemClock
from agent_deal.crypto import public_key, sign
from agent_deal.demo_keys import BUYER_DID, SELLER_DID, TIMEOUT_ACTOR, demo_signers
from agent_deal.ids import Uuid7EventIdGenerator
from agent_deal.policies.builtin import SandboxAttestationPredicate
from agent_deal.store import SqliteStore

SOURCE = b"def total(values):\n    return sum(values)\n"
ISSUER_SEED = hashlib.sha256(b"agent-deal/standalone/external-runner").digest()
ISSUER_DID = str(DID.from_key(public_key(ISSUER_SEED)))
ISSUED_AT = "2024-01-01T00:00:00.000000Z"


def external_attestation(artifact_sha256: str) -> dict:
    """Produce the spec envelope using only canonical JSON + Ed25519.

    A real external system would use its own JCS/Ed25519 library; this demo uses
    agent-deal's reference primitives solely to keep the example dependency-free.
    """
    envelope = {
        "artifact_sha256": artifact_sha256,
        "issuer_did": ISSUER_DID,
        "tool": "agent-sandbox",
        "receipt": {
            "success": True,
            "checks_passed": True,
            "verdict": "allow",
            "backend": "external-runner",
        },
        "issued_at": ISSUED_AT,
    }
    envelope["signature"] = sign(ISSUER_SEED, canonical_json(envelope)).hex()
    return envelope


def main() -> int:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="agent-deal-standalone-"))
    artifact_sha = hashlib.sha256(SOURCE).hexdigest()
    envelope = external_attestation(artifact_sha)

    print("== external runner (no agent-sandbox import) ==")
    print(f"  artifact: {artifact_sha}")
    print(f"  issuer:   {ISSUER_DID}")
    print(f"  envelope: {sorted(envelope)}")
    print(f"  signature: {len(envelope['signature'])} hex chars")

    clock = SystemClock()
    store = SqliteStore(workdir / "deal.db", clock=clock, id_generator=Uuid7EventIdGenerator())
    evidence_store = EvidenceStore(workdir / "cas", clock=clock, index=store)
    ledger = MockLedger(clock=clock)
    registry = PolicyRegistry()
    registry.register(
        "sandbox.attestation",
        "1.0.0",
        lambda: SandboxAttestationPredicate(evidence_store, allowed_issuers=[ISSUER_DID]),
    )
    registry.register("always.pass", "1.0.0", lambda: AlwaysPassPredicate())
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
    terms = TradeTerms(
        title="external attestation demo",
        amount=Amount(minor=100, currency="USD"),
        dispute_window=timedelta(hours=24),
        verification_timeout=timedelta(hours=1),
        settlement_timeout=timedelta(hours=1),
        arbitration_timeout=timedelta(hours=1),
        verification_policy=PolicyRef("sandbox.attestation", "1.0.0"),
        arbitration_policy=PolicyRef("always.pass", "1.0.0"),
        artifact_hash=artifact_sha,
    )
    engine.propose(trade_id="trd_standalone", buyer=buyer, seller=seller, terms=terms)
    engine.fund(trade_id="trd_standalone", actor=buyer, command_id="fund")
    engine.deliver(
        trade_id="trd_standalone",
        actor=seller,
        delivery=Delivery(
            delivery_id="dly_standalone",
            summary="external artifact",
            artifacts=(ArtifactRef("sum.py", artifact_sha, len(SOURCE)),),
            manifest_sha256=artifact_sha,
            evidence_refs=(),
            submitted_at=clock.now(),
        ),
        command_id="deliver",
    )
    engine.attach_evidence(
        trade_id="trd_standalone",
        actor=seller,
        data=json.dumps(envelope, sort_keys=True).encode(),
        kind="sandbox_attestation",
        media_type="application/json",
        command_id="evidence",
    )
    view = engine.verify(trade_id="trd_standalone", actor=buyer, command_id="verify")
    print("== agent-deal ==")
    print(f"  verify: {view.status.value}")
    settled = engine.settle(trade_id="trd_standalone", actor=buyer, command_id="settle")
    print(f"  final:  {settled.status.value}, released {settled.released_minor}")
    if view.status is not TradeStatus.VERIFIED or settled.status is not TradeStatus.SETTLED:
        print("  ERROR: standalone envelope did not settle")
        return 1
    assert "agent_sandbox" not in sys.modules, "demo must not import agent-sandbox"
    print("\nOK: external spec envelope alone settled the deal.")
    return 0



if __name__ == "__main__":
    raise SystemExit(main())
