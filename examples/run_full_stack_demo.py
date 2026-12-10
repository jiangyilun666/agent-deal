"""Full-stack demo: contract -> supply -> sandbox -> signed attestation -> settlement.

This is the *actual* integration, not a mock:

1. ``agent-contract`` parses a delivery contract and produces its canonical digest;
2. ``agent-supply`` audits the delivered skill directory and emits a
   ``sandbox_policy_hint``;
3. ``agent-sandbox.load_policy_from_hint`` consumes that hint, applies the read
   root, and executes the code with the resulting policy;
4. ``agent-sandbox`` returns a standard attestation receipt and
   ``sign_attestation`` wraps it in the signed Envelope ``agent-deal`` expects
   (``artifact_sha256`` / ``issuer_did`` / ``tool`` / ``receipt`` / ``signature``);
5. ``agent-deal`` escrows the deal and only releases the funds when the signed
   envelope verifies against the delivery manifest.

The buyer, seller, arbiter and timeout actor all sign with the deterministic
demo keys from :mod:`agent_deal.demo_keys`; the sandbox issuer is a fresh
agent-supply keypair so the attestation is independent of the two traders.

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
    DID,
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
from agent_deal.clock import SystemClock  # noqa: E402
from agent_deal.demo_keys import (  # noqa: E402
    BUYER_DID,
    SELLER_DID,
    TIMEOUT_ACTOR,
    demo_signers,
)
from agent_deal.ids import Uuid7EventIdGenerator  # noqa: E402
from agent_deal.models.enums import ArbitrationAction  # noqa: E402
from agent_deal.models.state import ArtifactRef  # noqa: E402
from agent_deal.policies.builtin import (  # noqa: E402
    FixedArbiter,
    SandboxAttestationPredicate,
)
from agent_deal.store import SqliteStore  # noqa: E402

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
# 3. the delivered code (statically checked, and executed if the host allows)
# ---------------------------------------------------------------------------

SOURCE = '''
def total(values):
    with open("/workspace/config.json", "r", encoding="utf-8") as handle:
        handle.read()
    return sum(values)


def mean(values):
    return total(values) / len(values)
'''

#: A fixed issued_at keeps the signed envelope byte-reproducible for a given key.
ISSUED_AT = "2024-01-01T00:00:00.000000Z"


def main() -> int:
    workdir = pathlib.Path(tempfile.mkdtemp(prefix="agent-deal-demo-"))
    contract_path = workdir / "contract.json"
    contract_path.write_text(json.dumps(CONTRACT), encoding="utf-8")

    print("== 1. agent-contract ==")
    loaded = agent_contract.load_contract(contract_path)
    contract_digest = agent_contract.canonical_digest(CONTRACT)
    print(f"  contract: {loaded.contract.name} v{loaded.contract.version}")
    print(f"  digest:   {contract_digest}")

    print("== 2. agent-supply (issuer keypair) ==")
    issuer_private, issuer_public = agent_supply.create_keypair()
    issuer_did = str(DID.from_key(issuer_public.public_key))
    print(f"  issuer:   {issuer_did}")

    print("== 3. agent-supply (AST audit -> sandbox_policy_hint) ==")
    skill_dir = workdir / "skill"
    skill_dir.mkdir()
    source_bytes = SOURCE.encode()
    source_path = skill_dir / "sum.py"
    source_path.write_bytes(source_bytes)
    manifest = {
        "name": "sum-service-code",
        "version": "1.0.0",
        "author": "demo",
        "publisher_did": issuer_did,
        "description": "sum/mean demo skill",
        "permissions": {
            "file_read": ["config.json"],
            "file_write": [],
            "network_access": False,
            "shell_execution": False,
        },
        "dependencies": [],
    }
    (skill_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    audit_report = agent_supply.audit_skill_dir(skill_dir)
    assert audit_report.ok
    hint = audit_report.to_dict()["sandbox_policy_hint"]
    assert isinstance(hint, dict)
    print(f"  hint: read={hint['filesystem']['read_only']} "
          f"network={hint['network']['enabled']} shell={hint['shell']['enabled']} "
          f"denied={hint['denied_capabilities']}")

    print("== 4. agent-sandbox (hint -> policy -> real run -> signed envelope) ==")
    policy = agent_sandbox.load_policy_from_hint(
        hint,
        base_policy=agent_sandbox.SandboxPolicy(allow_degraded=True),
        initial_files={"/workspace/config.json": b'{"scale": 1}'},
    )
    artifact_sha256 = hashlib.sha256(source_bytes).hexdigest()
    receipt = agent_sandbox.generate_attestation(source_path, policy)
    assert receipt["code_sha256"] == artifact_sha256
    execution = receipt["execution"]
    print(f"  artifact: {artifact_sha256}")
    print(f"  verdict:  {receipt['verdict']} (static={receipt['static']['passed']}, "
          f"run={execution['success']} on {execution['backend']})")

    # The signature is produced by agent-supply over the canonical envelope; the
    # envelope shape itself is owned by agent-sandbox.
    envelope = agent_sandbox.sign_attestation(
        receipt,
        issuer_did=issuer_did,
        issued_at=ISSUED_AT,
        signer=lambda message: agent_supply.ed25519_sign(issuer_private.seed, message),
    )
    assert envelope["artifact_sha256"] == artifact_sha256
    print(f"  envelope: {sorted(envelope)}")
    print(f"  signature: {len(str(envelope['signature']))} hex chars")

    print("== 5. agent-deal (settlement) ==")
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
    print(f"  buyer:    {buyer.did}")
    print(f"  seller:   {seller.did}")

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
        evidence_refs=(),
        submitted_at=clock.now(),
    )
    engine.deliver(trade_id="trd_demo", actor=seller, delivery=delivery, command_id="d")
    engine.attach_evidence(
        trade_id="trd_demo",
        actor=seller,
        data=json.dumps(envelope, sort_keys=True).encode(),
        kind="sandbox_attestation",
        media_type="application/json",
        command_id="e",
    )
    view = engine.verify(trade_id="trd_demo", actor=buyer, command_id="v")
    print(f"  verify:   {view.status.value}")

    events = store.load_events("trd_demo")
    snapshot = SnapshotEngine().take(events)
    print(f"  events:   {len(events)}, state_hash: {view.state_hash[:16]}...")
    print(f"  snapshot: seq {snapshot.at_seq}, {snapshot.event_count} events")

    settled = engine.settle(trade_id="trd_demo", actor=buyer, command_id="s")
    print(f"  final:    {settled.status.value}, released {settled.released_minor}")

    if view.status is not TradeStatus.VERIFIED:
        print("  ERROR: the sandbox attestation did not verify")
        return 1
    if settled.status is not TradeStatus.SETTLED:
        print("  ERROR: settlement did not complete")
        return 1
    print("\nOK: agent-sandbox receipt, supply-signed envelope, agent-deal released the escrow.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
