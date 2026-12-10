"""The command engine: the only place that writes business events.

Write ordering (fixed by P5 decision, see DESIGN.md and the module docstring):

    load view -> guards -> predicate/arbiter -> contract checks -> Ledger (idempotent)
             -> append event(s) with inline ``ledger_txn_id``s

Why Ledger before append: ``MockLedger`` is in-memory and does not survive a
process restart, so "Ledger succeeded but append failed" is self-healing -- on
restart the ledger is empty again and the caller simply retries the whole
command; the ledger op idempotently returns the original txn id and the append
runs again.  A real ledger would need an outbox, which is out of MVP scope.

The engine is the **single write entry point**: callers must not reach for
``store.append_event`` directly to write business events, because only the
engine applies guards, contract validation and ledger consistency.  The clock
injected here must be the *same* instance the store uses, otherwise the instant
the guards judge on differs from the instant the store stamps.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any

from agent_deal.clock import Clock
from agent_deal.errors import (
    CommandRejectedError,
    EngineInvariantError,
    GuardViolation,
    PredicateInfrastructureError,
    SecurityViolationError,
    SigningRequiredError,
)
from agent_deal.events.envelope import EventDraft, TradeEvent, sign_event
from agent_deal.events.payloads import (
    ArbitrationDecided,
    DeliverySubmitted,
    DisputeOpened,
    EscrowFunded,
    EvidenceAttached,
    PayloadBase,
    SecurityViolation,
    SettlementReleased,
    TradeCancelled,
    TradeProposed,
    VerificationFailed,
    VerificationPassed,
)
from agent_deal.evidence.models import Evidence
from agent_deal.evidence.store import EvidenceStore
from agent_deal.hashing import GENESIS_PREV_HASH
from agent_deal.ids import EventIdGenerator
from agent_deal.ledger.protocol import Ledger
from agent_deal.machine.guards import run_guards
from agent_deal.machine.transitions import resolve
from agent_deal.models.did import DID
from agent_deal.models.enums import ArbitrationAction, Role, TradeStatus
from agent_deal.models.money import Amount, split
from agent_deal.models.state import (
    Actor,
    Delivery,
    Dispute,
    TradeTerms,
    TradeView,
    format_event_time,
)
from agent_deal.observability.tracer import DeterministicTracer, Span, Tracer
from agent_deal.policies.protocol import (
    ArbitrationDecision,
    validate_arbitration_decision,
    validate_verification_result,
)
from agent_deal.policies.registry import PolicyRegistry
from agent_deal.sanitizer import scan_delivery
from agent_deal.store.protocol import TradeStore

__all__ = ["TickResult", "TradeEngine"]

_TIMEOUT_ACTOR = Actor(
    Role.ARBITER, DID.parse("did:key:z6MkpsB6wBxfpKVu89k7CjmmGrNk7YtTC7Dw6JnWiLxxhyzm")
)


@dataclass(frozen=True, slots=True)
class TickResult:
    """One deadline the tick driver noticed (and applied)."""

    trade_id: str
    deadline_kind: str
    command_id: str
    triggered: bool


def _delivery_from_events(events: Sequence[TradeEvent]) -> Delivery | None:
    for event in reversed(events):
        payload = event.payload
        if isinstance(payload, DeliverySubmitted):
            return Delivery(
                delivery_id=payload.delivery_id,
                summary=payload.summary,
                artifacts=payload.artifacts,
                manifest_sha256=payload.manifest_sha256,
                evidence_refs=payload.evidence_refs,
                submitted_at=payload.submitted_at,
                commit=payload.commit,
            )
    return None


def _dispute_from_events(events: Sequence[TradeEvent], view: TradeView) -> Dispute | None:
    for event in reversed(events):
        payload = event.payload
        if isinstance(payload, DisputeOpened):
            return Dispute(
                dispute_id=payload.dispute_id,
                opened_by=payload.opened_by,
                reason_code=payload.reason_code,
                claim=payload.claim,
                evidence_refs=payload.evidence_refs,
                opened_at=payload.opened_at,
                deadline=payload.deadline,
            )
        if isinstance(payload, VerificationFailed):
            # A failed verification auto-opens the dispute; synthesize the parts
            # VerificationFailed does not carry.
            return Dispute(
                dispute_id=payload.dispute_id,
                opened_by=view.buyer,
                reason_code="verification_failed",
                claim=payload.reason,
                evidence_refs=payload.evidence_refs,
                opened_at=payload.opened_at,
                deadline=payload.deadline,
            )
    return None


def _evidence_from_events(events: Sequence[TradeEvent]) -> list[Evidence]:
    result: list[Evidence] = []
    for event in events:
        payload = event.payload
        if isinstance(payload, EvidenceAttached):
            result.append(
                Evidence(
                    sha256_hex=payload.sha256,
                    kind=payload.kind,
                    size_bytes=payload.size_bytes,
                    created_at=payload.attached_at,
                    media_type=payload.media_type,
                )
            )
    return result


class TradeEngine:
    """All dependencies are injected; nothing is constructed inside."""

    def __init__(
        self,
        store: TradeStore,
        ledger: Ledger,
        evidence_store: EvidenceStore,
        registry: PolicyRegistry,
        clock: Clock,
        id_generator: EventIdGenerator,
        tracer: Tracer | None = None,
        signers: Mapping[str, Any] | None = None,
        timeout_actor: Actor | None = None,
    ) -> None:
        self._store = store
        self._ledger = ledger
        self._evidence_store = evidence_store
        self._registry = registry
        self._clock = clock
        self._ids = id_generator
        self._tracer: Tracer = tracer if tracer is not None else DeterministicTracer()
        self._signers: Mapping[str, Any] = dict(signers or {})
        self._timeout_actor: Actor = timeout_actor if timeout_actor is not None else _TIMEOUT_ACTOR

    # -- helpers -----------------------------------------------------------

    def _signed(self, draft: EventDraft) -> EventDraft:
        """Sign the draft with the actor's key, when the engine holds one.

        The signature is part of the hashed envelope, so a later edit to the
        event breaks both the hash chain and the signature.
        """
        signer = self._signers.get(str(draft.actor.did))
        if signer is None:
            raise SigningRequiredError(
                f"no signing key for actor {draft.actor.did}; every event must be signed"
            )
        return sign_event(draft, signer)

    def _cmd_id(self, trade_id: str, command_id: str | None) -> str:
        return command_id if command_id is not None else self._ids.new_event_id(trade_id)

    def _trace(self, command_id: str, event_type: str) -> Span:
        """Open the span every event of this command is recorded under."""
        return self._tracer.start_span(f"event.{event_type}", seed=command_id)

    def _run_guards(
        self, view: TradeView, actor: Actor, payload: PayloadBase, command_id: str
    ) -> None:
        span = self._trace(command_id, payload.EVENT_TYPE)
        probe = TradeEvent(
            event_id="probe",
            trade_id=view.trade_id,
            seq=view.version + 1,
            event_type=payload.EVENT_TYPE,
            actor=actor,
            payload=payload,
            created_at=self._clock.now(),
            command_id=command_id,
            prev_hash=GENESIS_PREV_HASH,
            trace_id=span.trace_id,
            span_id=span.span_id,
        )
        action = payload.action if isinstance(payload, ArbitrationDecided) else None
        transition = resolve(view.status, probe.event_type, action)
        try:
            run_guards(transition, view, probe)
        except GuardViolation as exc:
            raise CommandRejectedError(exc) from exc

    def _append(
        self, view: TradeView, actor: Actor, payload: PayloadBase, command_id: str
    ) -> TradeView:
        span = self._trace(command_id, payload.EVENT_TYPE)
        draft = EventDraft(
            event_id="draft",
            trade_id=view.trade_id,
            seq=view.version + 1,
            event_type=payload.EVENT_TYPE,
            actor=actor,
            payload=payload,
            created_at=self._clock.now(),
            command_id=command_id,
            trace_id=span.trace_id,
            span_id=span.span_id,
        )
        self._store.append_event(
            self._signed(draft), idempotency_key=command_id, expected_version=view.version
        )
        return self._store.replay(view.trade_id)

    # -- commands ----------------------------------------------------------

    def propose(
        self,
        *,
        trade_id: str,
        buyer: Actor,
        seller: Actor,
        terms: TradeTerms,
        command_id: str | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        payload = TradeProposed(buyer=buyer, seller=seller, terms=terms)
        span = self._trace(command_id, "TradeProposed")
        draft = EventDraft(
            event_id="draft",
            trade_id=trade_id,
            seq=1,
            event_type="TradeProposed",
            actor=buyer,
            payload=payload,
            created_at=self._clock.now(),
            command_id=command_id,
            trace_id=span.trace_id,
            span_id=span.span_id,
        )
        self._store.append_event(
            self._signed(draft), idempotency_key=command_id, expected_version=0
        )
        return self._store.replay(trade_id)

    def fund(self, *, trade_id: str, actor: Actor, command_id: str | None = None) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        amount = view.terms.amount
        probe = EscrowFunded(amount=amount, ledger_ref="pending", reserved_at=self._clock.now())
        self._run_guards(view, actor, probe, command_id)
        txn = self._ledger.reserve(trade_id, amount, key=f"{command_id}:reserve")
        return self._append(view, actor, replace(probe, ledger_ref=txn.txn_id), command_id)

    def deliver(
        self,
        *,
        trade_id: str,
        actor: Actor,
        delivery: Delivery,
        command_id: str | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        verdict = scan_delivery(delivery)
        if not verdict.clean:
            self._record_security_violation(view, actor, delivery, verdict, command_id)
            raise SecurityViolationError(verdict.rule, verdict.excerpt)
        payload = DeliverySubmitted(
            delivery_id=delivery.delivery_id,
            commit=delivery.commit,
            summary=delivery.summary,
            artifacts=delivery.artifacts,
            manifest_sha256=delivery.manifest_sha256,
            evidence_refs=delivery.evidence_refs,
            submitted_at=self._clock.now(),
        )
        self._run_guards(view, actor, payload, command_id)
        return self._append(view, actor, payload, command_id)

    def attach_evidence(
        self,
        *,
        trade_id: str,
        actor: Actor,
        data: bytes,
        kind: str,
        media_type: str | None = None,
        description: str = "",
        command_id: str | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        evidence = self._evidence_store.put(data, kind, media_type)
        payload = EvidenceAttached(
            evidence_id=f"evd_{command_id}",
            sha256=evidence.sha256_hex,
            kind=evidence.kind,
            uri=evidence.uri,
            media_type=evidence.media_type,
            size_bytes=evidence.size_bytes,
            submitted_by=actor,
            description=description,
            attached_at=self._clock.now(),
        )
        self._run_guards(view, actor, payload, command_id)
        return self._append(view, actor, payload, command_id)

    def verify(self, *, trade_id: str, actor: Actor, command_id: str | None = None) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        events = self._store.load_events(trade_id)
        delivery = _delivery_from_events(events)
        if delivery is None:
            raise EngineInvariantError("no delivery found for verification")
        evidence = _evidence_from_events(events)

        predicate_ref = view.terms.verification_policy
        predicate = self._registry.get(predicate_ref)
        result = predicate.verify(view, delivery, evidence)
        validate_verification_result(result, self._evidence_store)
        if result.infrastructure_error:
            raise PredicateInfrastructureError(
                f"predicate {predicate_ref.name}@{predicate_ref.version} failed: {result.reason}"
            )

        now = self._clock.now()
        if result.passed:
            payload: PayloadBase = VerificationPassed(
                predicate=predicate_ref,
                reason=result.reason,
                evidence_refs=result.evidence_refs,
                metadata=dict(result.metadata),
                duration_ms=0,
                verified_at=now,
            )
        else:
            payload = VerificationFailed(
                predicate=predicate_ref,
                reason=result.reason,
                evidence_refs=result.evidence_refs,
                metadata=dict(result.metadata),
                duration_ms=0,
                dispute_id=f"dsp_{command_id}",
                opened_at=now,
                deadline=now + view.terms.arbitration_timeout,
            )
        self._run_guards(view, actor, payload, command_id)
        return self._append(view, actor, payload, command_id)

    def dispute(
        self,
        *,
        trade_id: str,
        actor: Actor,
        reason_code: str,
        claim: str,
        evidence_refs: tuple[str, ...] = (),
        command_id: str | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        now = self._clock.now()
        payload = DisputeOpened(
            dispute_id=f"dsp_{command_id}",
            opened_by=actor,
            reason_code=reason_code,
            claim=claim,
            evidence_refs=evidence_refs,
            opened_at=now,
            deadline=now + view.terms.arbitration_timeout,
        )
        self._run_guards(view, actor, payload, command_id)
        return self._append(view, actor, payload, command_id)

    def arbitrate(
        self,
        *,
        trade_id: str,
        actor: Actor,
        command_id: str | None = None,
        decision: ArbitrationDecision | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        events = self._store.load_events(trade_id)
        dispute = _dispute_from_events(events, view)
        if dispute is None:
            raise EngineInvariantError("no dispute found for arbitration")
        evidence = _evidence_from_events(events)

        arbiter_ref = view.terms.arbitration_policy
        if decision is None:
            arbiter = self._registry.get(arbiter_ref)
            decision = arbiter.resolve(view, dispute, evidence)
            decided_by = arbiter_ref.name
        else:
            decided_by = "manual"
        validate_arbitration_decision(decision)

        released_minor, refunded_minor, ledger_refs = self._apply_arbitration_ledger(
            trade_id, view, decision, command_id
        )
        currency = view.terms.amount.currency
        payload = ArbitrationDecided(
            action=decision.action,
            reason=decision.reason,
            decided_by=decided_by,
            released=Amount(released_minor, currency),
            refunded=Amount(refunded_minor, currency),
            ledger_refs=ledger_refs,
            trigger="arbiter",
            evidence_refs=dispute.evidence_refs,
            seller_bps=decision.seller_bps,
            decided_at=self._clock.now(),
        )
        self._run_guards(view, actor, payload, command_id)
        return self._append(view, actor, payload, command_id)

    def settle(
        self,
        *,
        trade_id: str,
        actor: Actor,
        command_id: str | None = None,
        trigger: str = "verification",
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        currency = view.terms.amount.currency
        amount = Amount(view.reserved_minor, currency)
        probe = SettlementReleased(released=amount, ledger_ref="pending", trigger=trigger,
                                   settled_at=self._clock.now())
        self._run_guards(view, actor, probe, command_id)
        txn = self._ledger.release(trade_id, amount, key=f"{command_id}:release")
        return self._append(view, actor, replace(probe, ledger_ref=txn.txn_id), command_id)

    def cancel(
        self,
        *,
        trade_id: str,
        actor: Actor,
        reason: str,
        consent: tuple[str, str] | None = None,
        command_id: str | None = None,
        trigger: str | None = None,
    ) -> TradeView:
        command_id = self._cmd_id(trade_id, command_id)
        view = self._store.replay(trade_id)
        refund = Amount(view.reserved_minor, view.terms.amount.currency)
        effective_trigger = trigger if trigger is not None else ("mutual" if consent else "buyer")
        probe = TradeCancelled(
            reason=reason,
            trigger=effective_trigger,
            refund=refund,
            ledger_ref="pending" if refund.minor > 0 else "",
            consent=consent,
        )
        self._run_guards(view, actor, probe, command_id)
        txn = None
        if refund.minor > 0:
            txn = self._ledger.refund(trade_id, refund, key=f"{command_id}:refund")
        payload = replace(probe, ledger_ref=txn.txn_id if txn else "")
        return self._append(view, actor, payload, command_id)

    def tick(self) -> list[TickResult]:
        results: list[TickResult] = []
        for trade_id in self._store.list_trades():
            view = self._store.replay(trade_id)
            if view.status.is_terminal:
                continue
            due = self._due_deadline(view)
            if due is None:
                continue
            kind, deadline = due
            command_id = f"tick:{trade_id}:{kind}:{format_event_time(deadline)}"
            self._apply_tick(trade_id, view, kind, command_id)
            results.append(TickResult(trade_id, kind, command_id, True))
        return results

    # -- internals ---------------------------------------------------------

    def _record_security_violation(
        self,
        view: TradeView,
        actor: Actor,
        delivery: Delivery,
        verdict: object,
        command_id: str,
    ) -> None:
        payload = SecurityViolation(
            delivery_id=delivery.delivery_id,
            rule=verdict.rule,  # type: ignore[attr-defined]
            excerpt=verdict.excerpt,  # type: ignore[attr-defined]
            submitted_by=actor,
            detected_at=self._clock.now(),
        )
        self._run_guards(view, actor, payload, command_id)
        self._append(view, actor, payload, command_id)

    def _apply_arbitration_ledger(
        self,
        trade_id: str,
        view: TradeView,
        decision: ArbitrationDecision,
        command_id: str,
    ) -> tuple[int, int, tuple[str, ...]]:
        currency = view.terms.amount.currency
        reserved = view.reserved_minor
        action = decision.action
        if action is ArbitrationAction.RELEASE:
            released, refunded = reserved, 0
        elif action is ArbitrationAction.REFUND:
            released, refunded = 0, reserved
        else:  # SPLIT
            bps = decision.seller_bps
            if bps is None:  # pragma: no cover - validate_arbitration_decision rejected it
                raise EngineInvariantError("split decision without seller_bps")
            released_amt, refunded_amt = split(Amount(reserved, currency), bps)
            released, refunded = released_amt.minor, refunded_amt.minor

        refs: list[str] = []
        if released > 0:
            release_txn = self._ledger.release(
                trade_id, Amount(released, currency), key=f"{command_id}:release"
            )
            refs.append(release_txn.txn_id)
        if refunded > 0:
            refund_txn = self._ledger.refund(
                trade_id, Amount(refunded, currency), key=f"{command_id}:refund"
            )
            refs.append(refund_txn.txn_id)
        return released, refunded, tuple(refs)

    def _due_deadline(self, view: TradeView) -> tuple[str, datetime] | None:
        now = self._clock.now()
        if view.status is TradeStatus.ESCROWED:
            deadline = view.terms.delivery_deadline
            if deadline is not None and now > deadline:
                return ("delivery", deadline)
        elif view.status is TradeStatus.DELIVERED:
            if view.delivered_at is None:  # pragma: no cover - status implies it
                raise EngineInvariantError("DELIVERED trade has no delivered_at")
            deadline = view.delivered_at + view.terms.verification_timeout
            if now > deadline:
                return ("verification", deadline)
        elif view.status is TradeStatus.VERIFIED:
            if view.verified_at is None:  # pragma: no cover - status implies it
                raise EngineInvariantError("VERIFIED trade has no verified_at")
            deadline = view.verified_at + view.terms.settlement_timeout
            if now > deadline:
                return ("settlement", deadline)
        elif view.status is TradeStatus.DISPUTED:
            if view.disputed_at is None:  # pragma: no cover - status implies it
                raise EngineInvariantError("DISPUTED trade has no disputed_at")
            deadline = view.disputed_at + view.terms.arbitration_timeout
            if now > deadline:
                return ("arbitration", deadline)
        return None

    def _apply_tick(self, trade_id: str, view: TradeView, kind: str, command_id: str) -> None:
        if kind == "delivery":
            self.cancel(
                trade_id=trade_id, actor=view.buyer, reason="delivery_deadline_passed",
                trigger="timeout", command_id=command_id,
            )
        elif kind == "verification":
            self.dispute(
                trade_id=trade_id, actor=view.buyer, reason_code="verification_timeout",
                claim="no verification result by the deadline", command_id=command_id,
            )
        elif kind == "settlement":
            self.settle(
                trade_id=trade_id, actor=view.buyer, trigger="timeout", command_id=command_id
            )
        elif kind == "arbitration":
            self._arbitrate_timeout(trade_id, view, command_id)
        else:  # pragma: no cover - deadline kinds are a closed set
            raise EngineInvariantError(f"unknown deadline kind {kind!r}")

    def _arbitrate_timeout(self, trade_id: str, view: TradeView, command_id: str) -> None:
        """Default a timed-out dispute to a full refund.

        This deliberately does **not** read ``terms.arbitration_policy``: the
        timeout default is a conservative policy choice, not an arbiter's
        verdict.  When the machine must decide for a party that went silent
        ("沉默即升级"), refunding the buyer is the least-bad default -- release
        would hand money to a seller the buyer is contesting, and a split would
        invent a share nobody asked for.
        """
        currency = view.terms.amount.currency
        reserved = view.reserved_minor
        txn = self._ledger.refund(trade_id, Amount(reserved, currency), key=f"{command_id}:refund")
        payload = ArbitrationDecided(
            action=ArbitrationAction.REFUND,
            reason="arbitration_deadline_passed",
            decided_by="timeout",
            released=Amount(0, currency),
            refunded=Amount(reserved, currency),
            ledger_refs=(txn.txn_id,),
            trigger="timeout",
            evidence_refs=(),
            seller_bps=None,
            decided_at=self._clock.now(),
        )
        actor = self._timeout_actor
        self._run_guards(view, actor, payload, command_id)
        self._append(view, actor, payload, command_id)
