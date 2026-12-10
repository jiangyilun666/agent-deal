"""Full-stack demo: contract -> supply -> sandbox -> settlement.

This is the *actual* integration, not a mock:

1. ``agent-contract`` parses a delivery contract and produces its canonical digest;
2. ``agent-supply`` mints the issuer key and signs the sandbox receipt;
3. ``agent-sandbox`` statically checks (and, where the host allows, executes)
   the delivered code, producing a real ``ExecutionResult``;
4. ``agent-deal`` escrows the deal, and its ``sandbox.attestation`` predicate
   only releases funds when the **signed** receipt verifies against the
   delivery manifest.

Run from the agent-deal venv:

    python examples/run_full_stack_demo.py
"""

from __future__ import annotations

import hashlib
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKSPACE = ROOT.parent
SIBLINGS = ("agent-contract", "agent-supply", "agent-sandbox")

_paths: list[str] = []
for name in SIBLINGS:
    src = WORKSPACE / name / "src"
    if src.exists():
        sys.path.insert(0, str(src))
        _paths.append(str(src))
if _paths:
    os.environ["PYTHONPATH"] = os.pathsep.join(_paths + [os.environ.get("PYTHONPATH", "")])

import agent_contract  # noqa: E402
import agent_sandbox  # noqa: E402
import agent_supply  # noqa: E402

from agent_deal import (  # noqa: E402
    Actor,
    Amount,
    Delivery,
    EvidenceStore,
    MockLedger,
    PolicyRef,
    PolicyRegistry,
    Role,
    SnapshotEngine,
    TradeEngine,
    TradeStatus,
    TradeTerms,
)
from agent_deal.clock import SystemClock
from agent_deal.ids import Uuid7EventIdGenerator
from agent_deal.models.enums import ArbitrationAction  # noqa: E402
from agent_deal.models.state import ArtifactRef
from agent_deal.policies.builtin import (
    FixedArbiter,  # noqa: E402
    SandboxAttestationPredicate,
)
from agent_deal.store import SqliteStore

# ---------------------------------------------------------------------------
# 1. contract: the delivery interface the buyer and seller agreed on
# ---------------------------------------------------------------------------

CONTRACT = {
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

# ---------------------------------------------------------------------------
# 3. the delivered code (statistically checked, and executed if the host allows)
# ---------------------------------------------------------------------------

SOURCE = '''
def total(values):
    return sum(values)


def mean(values):
    return total(values) / len(values)
'''


def main() -> int:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="agent-deal-demo-"))
    contract_path = workdir / "contract.json"
    contract_path.write_text(json.dumps(CONTRACT), encoding="utf-8")

    print("== 1. agent-contract ==")
    loaded = agent_contract.load_contract(contract_path)
    contract_digest = agent_contract.canonical_digest(CONTRACT)
    print(f"  contract: {loaded.contract.name} v{loaded.contract.version}")
    print(f"  digest:   {contract_digest}")

    print("== 2. agent-supply (issuer key) ==")
    private_key, public_key = agent_supply.create_keypair()
    issuer_did = _did_from_public_key(public_key.public_key)
    print(f"  issuer:   {issuer_did}")

    print("== 3. agent-sandbox (real check + run) ==")
    source_bytes = SOURCE.encode()
    artifact_sha256 = hashlib.sha256(source_bytes).hexdigest()
    violations = agent_sandbox.check_source(SOURCE)
    result = agent_sandbox.run(SOURCE)
    print(f"  static violations: {len(violations)}")
    print(f"  run success:       {result.success} (backend {result.backend})")
    if not result.success:
        print(f"  run note:          {result.policy_violations}")

    receipt = {
        "artifact_sha256": artifact_sha256,
        "issuer_did": issuer_did,
        "tool": "agent-sandbox",
        "contract_digest": contract_digest,
        "receipt": {
            "success": result.success,
            "backend": result.backend,
            "exit_code": result.exit_code,
            "static_violations": len(violations),
            "policy_violations": list(result.policy_violations),
        },
        "issued_at": "2024-01-01T00:00:00.000000Z",
    }
    import agent_deal

    receipt["signature"] = agent_supply.ed25519_sign(
        private_key.seed, agent_deal.canonical_json(receipt)
    ).hex()
    print(f"  receipt signed:    {len(receipt['signature'])} hex chars")

    print("== 4. agent-deal (settlement) ==")
    clock = SystemClock()
    store = SqliteStore(workdir / "deal.db", clock=clock, id_generator=Uuid7EventIdGenerator())
    evidence_store = EvidenceStore(workdir / "cas", clock=clock, index=store)
    ledger = MockLedger(clock=clock)
    registry = PolicyRegistry()
    registry.register("fixed.refund", "1.0.0", lambda: FixedArbiter(ArbitrationAction.REFUND))
    registry.register(
        "sandbox.attestation",
        "1.0.0",
        lambda: SandboxAttestationPredicate(evidence_store, allowed_issuers=[issuer_did]),
    )
    engine = TradeEngine(
        store, ledger, evidence_store, registry, clock, Uuid7EventIdGenerator()
    )

    buyer = Actor(Role.BUYER, _did_from_text("buyer"))
    seller = Actor(Role.SELLER, _did_from_text("seller"))
    terms = TradeTerms(
        title="sum-service v1",
        amount=Amount(minor=12000, currency="USD"),
        dispute_window=__import__("datetime").timedelta(hours=24),
        verification_timeout=__import__("datetime").timedelta(hours=1),
        settlement_timeout=__import__("datetime").timedelta(hours=1),
        arbitration_timeout=__import__("datetime").timedelta(hours=1),
        verification_policy=PolicyRef("sandbox.attestation", "1.0.0"),
        arbitration_policy=PolicyRef("fixed.refund", "1.0.0"),
        artifact_hash=artifact_sha256,
    )
    engine.propose(trade_id="trd_demo", buyer=buyer, seller=seller, terms=terms, command_id="p")
    engine.fund(trade_id="trd_demo", actor=buyer, command_id="f")
    delivery = Delivery(
        delivery_id="dly_demo",
        summary="sum-service implementation",
        artifacts=(
            ArtifactRef(path="sum.py", sha256=artifact_sha256, size_bytes=len(source_bytes)),
        ),
        manifest_sha256=artifact_sha256,
        evidence_refs=("att_1",),
        submitted_at=clock.now(),
    )
    engine.deliver(trade_id="trd_demo", actor=seller, delivery=delivery, command_id="d")
    engine.attach_evidence(
        trade_id="trd_demo", actor=seller,
        data=json.dumps(receipt).encode(), kind="sandbox_attestation", command_id="e",
    )
    view = engine.verify(trade_id="trd_demo", actor=buyer, command_id="v")
    print(f"  status: {view.status.value}")

    snapshot = SnapshotEngine().take(store.load_events("trd_demo"))
    print(f"  events: {len(store.load_events('trd_demo'))}, state_hash: {view.state_hash[:16]}…")
    print(f"  snapshot: seq {snapshot.at_seq}, {snapshot.event_count} events")

    settled = engine.settle(trade_id="trd_demo", actor=buyer, command_id="s")
    print(f"  final: {settled.status.value}, released {settled.released_minor}")

    if settled.status is not TradeStatus.SETTLED:
        print("  ERROR: settlement did not complete")
        return 1
    print("\nOK: signed sandbox attestation released the escrow.")
    return 0


def _did_from_public_key(public: bytes) -> str:
    from agent_deal import DID

    return str(DID.from_key(public))


def _did_from_text(text: str) -> object:
    """Derive a stable did:key for a demo actor (Ed25519 over the name)."""
    import hashlib as _hashlib

    from agent_deal import DID

    seed = _hashlib.sha256(text.encode()).digest()
    from agent_deal.crypto import public_key

    return DID.from_key(public_key(seed))


if __name__ == "__main__":
    raise SystemExit(main())
