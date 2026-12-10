"""Pure guards: preconditions checked before an edge is taken.

Signature: ``guard(view, event) -> None`` or raise a :class:`GuardViolation`.

Two rules make this layer easy to trust:

1. **No clock.**  The evaluation instant is ``event.created_at`` -- the business
   time of the command that produced the event.  Guards therefore stay pure and
   replay stays deterministic.
2. **No mutation.**  Guards read a frozen :class:`TradeView` and either return or
   raise; they never write state.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from agent_deal.errors import (
    DeliveryTooLate,
    DisputeWindowClosed,
    GuardViolation,
    IdentityMismatchError,
    MissingMutualConsent,
    MissingRequiredEvidence,
    SignatureVerificationError,
    SigningRequiredError,
    VerificationTooLate,
)
from agent_deal.events.envelope import TradeEvent
from agent_deal.events.payloads import (
    ArbitrationDecided,
    DeliverySubmitted,
    DisputeOpened,
    EscrowFunded,
    EvidenceAttached,
    PayloadBase,
    SettlementReleased,
    TradeCancelled,
    VerificationFailed,
    VerificationPassed,
)
from agent_deal.machine.transitions import Transition
from agent_deal.models.enums import ArbitrationAction, Role, TradeStatus
from agent_deal.models.money import MAX_SELLER_BPS
from agent_deal.models.state import TradeView

__all__ = ["GUARD_NAMES", "GUARDS", "run_guards"]

GuardFn = Callable[[TradeView, TradeEvent], None]
_PayloadT = TypeVar("_PayloadT", bound=PayloadBase)


def _payload(event: TradeEvent, expected: type[_PayloadT]) -> _PayloadT:
    payload = event.payload
    if not isinstance(payload, expected):
        raise GuardViolation(f"guard expected {expected.EVENT_TYPE}, got {payload.EVENT_TYPE}")
    return payload


def _identity(role: Role) -> GuardFn:
    def guard(view: TradeView, event: TradeEvent) -> None:
        if event.actor.role is not role:
            raise GuardViolation(
                f"{event.event_type} requires role {role.value}, "
                f"but actor has {event.actor.role.value}"
            )

    return guard


def _identity_counterparty(view: TradeView, event: TradeEvent) -> None:
    if event.actor.role not in (Role.BUYER, Role.SELLER):
        raise GuardViolation(
            f"{event.event_type} must come from a counterparty, "
            f"but actor has {event.actor.role.value}"
        )


def _fund_amount_matches_terms(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, EscrowFunded)
    if view.reserved_minor != 0:
        raise GuardViolation("escrow is already funded")
    if payload.amount != view.terms.amount:
        raise GuardViolation(
            f"funded {payload.amount.minor} {payload.amount.currency} does not match "
            f"terms {view.terms.amount.minor} {view.terms.amount.currency}"
        )


def _cancel_no_funds(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, TradeCancelled)
    if view.reserved_minor != 0:
        raise GuardViolation("cannot cancel for free: the escrow holds funds")
    if payload.refund.minor != 0:
        raise GuardViolation("nothing was escrowed, so nothing can be refunded")


def _cancel_refunds_full_escrow(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, TradeCancelled)
    if payload.refund.minor != view.reserved_minor:
        raise GuardViolation(
            f"cancellation must refund the whole escrow: {view.reserved_minor} "
            f"minor units vs refund {payload.refund.minor}"
        )
    if payload.refund.currency != view.terms.amount.currency:
        raise GuardViolation("refund currency differs from the terms currency")


def _delivery_before_deadline(view: TradeView, event: TradeEvent) -> None:
    _payload(event, DeliverySubmitted)
    deadline = view.terms.delivery_deadline
    if deadline is not None and event.created_at > deadline:
        raise DeliveryTooLate(deadline, event.created_at)


def _delivery_evidence_complete(view: TradeView, event: TradeEvent) -> None:
    _payload(event, DeliverySubmitted)
    required = tuple(sorted(set(view.terms.required_evidence_kinds)))
    attached = {ref.kind for ref in view.evidence}
    missing = tuple(kind for kind in required if kind not in attached)
    if missing:
        raise MissingRequiredEvidence(missing, required)


def _verification_within_timeout(view: TradeView, event: TradeEvent) -> None:
    if view.status is not TradeStatus.DELIVERED:
        raise GuardViolation("verification requires a delivered trade")
    if view.delivered_at is None:
        raise GuardViolation("verification requires a delivery timestamp")
    deadline = view.delivered_at + view.terms.verification_timeout
    if event.created_at > deadline:
        raise VerificationTooLate(deadline, event.created_at)


def _verification_policy_matches_terms(view: TradeView, event: TradeEvent) -> None:
    payload = event.payload
    if isinstance(payload, (VerificationPassed, VerificationFailed)):
        policy = payload.predicate
    else:  # pragma: no cover - table wiring guarantees this branch
        raise GuardViolation(f"guard expected a verification event, got {payload.EVENT_TYPE}")
    expected = view.terms.verification_policy
    if (policy.name, policy.version) != (expected.name, expected.version):
        raise GuardViolation(
            f"policy {policy.name}@{policy.version} is not the one agreed in the terms "
            f"({expected.name}@{expected.version})"
        )


def _dispute_within_window(view: TradeView, event: TradeEvent) -> None:
    _payload(event, DisputeOpened)
    if view.delivered_at is None:
        raise GuardViolation("cannot dispute before anything was delivered")
    ends_at = view.delivered_at + view.terms.dispute_window
    # Inclusive boundary: exactly ends_at is in time, one microsecond later is not.
    if event.created_at > ends_at:
        raise DisputeWindowClosed(ends_at, event.created_at)


def _cancel_mutual_consent(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, TradeCancelled)
    consent = set(payload.consent or ())
    required = {view.buyer.agent_id, view.seller.agent_id}
    missing = required - consent
    if missing:
        raise MissingMutualConsent(
            f"cancelling a delivered trade needs both parties' consent; missing {sorted(missing)}"
        )


def _settlement_releases_full_amount(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, SettlementReleased)
    if view.released_minor != 0:
        raise GuardViolation("escrow was already released")
    if payload.released.minor != view.reserved_minor:
        raise GuardViolation(
            f"settlement must release the whole escrow: {view.reserved_minor} "
            f"minor units vs release {payload.released.minor}"
        )
    if payload.released.currency != view.terms.amount.currency:
        raise GuardViolation("release currency differs from the terms currency")


def _arbitration_sums_to_escrow(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, ArbitrationDecided)
    if payload.released.currency != view.terms.amount.currency:
        raise GuardViolation("decision currency differs from the terms currency")
    total = payload.released.minor + payload.refunded.minor
    if total != view.reserved_minor:
        raise GuardViolation(
            f"decision must distribute the whole escrow: {view.reserved_minor} "
            f"minor units vs {total} decided"
        )


def _arbitration_split_is_consistent(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, ArbitrationDecided)
    if payload.action is not ArbitrationAction.SPLIT:
        raise GuardViolation("split guard used on a non-split decision")
    bps = payload.seller_bps
    if bps is None:  # pragma: no cover - payload validation requires seller_bps for SPLIT
        raise GuardViolation("split decision has no seller_bps")
    if not 0 <= bps <= MAX_SELLER_BPS:  # pragma: no cover - payload validates this
        raise GuardViolation(f"seller_bps {bps} is out of range")
    expected_release = view.reserved_minor * bps // MAX_SELLER_BPS
    if payload.released.minor != expected_release:
        raise GuardViolation(
            f"split arithmetic is inconsistent: {bps} bps of {view.reserved_minor} is "
            f"{expected_release}, but the event released {payload.released.minor}"
        )


def _evidence_attachable(view: TradeView, event: TradeEvent) -> None:
    payload = _payload(event, EvidenceAttached)
    if any(ref.evidence_id == payload.evidence_id for ref in view.evidence):
        raise GuardViolation(f"evidence {payload.evidence_id} is already attached")


#: Guard name -> implementation.  ``machine.transitions`` refers to these names.
GUARDS: dict[str, GuardFn] = {
    "identity.buyer": _identity(Role.BUYER),
    "identity.seller": _identity(Role.SELLER),
    "identity.arbiter": _identity(Role.ARBITER),
    "identity.counterparty": _identity_counterparty,
    "fund.amount_matches_terms": _fund_amount_matches_terms,
    "cancel.no_funds": _cancel_no_funds,
    "cancel.refunds_full_escrow": _cancel_refunds_full_escrow,
    "cancel.mutual_consent": _cancel_mutual_consent,
    "delivery.before_deadline": _delivery_before_deadline,
    "delivery.evidence_complete": _delivery_evidence_complete,
    "verification.within_timeout": _verification_within_timeout,
    "verification.policy_matches_terms": _verification_policy_matches_terms,
    "dispute.within_window": _dispute_within_window,
    "settlement.releases_full_amount": _settlement_releases_full_amount,
    "arbitration.sums_to_escrow": _arbitration_sums_to_escrow,
    "arbitration.split_is_consistent": _arbitration_split_is_consistent,
    "evidence.attachable": _evidence_attachable,
}

GUARD_NAMES: frozenset[str] = frozenset(GUARDS)


def run_guards(transition: Transition, view: TradeView, event: TradeEvent) -> None:
    """Run every guard named by ``transition`` in table order."""
    for name in transition.guards:
        try:
            guard = GUARDS[name]
        except KeyError as exc:  # pragma: no cover - wiring bug, not user error
            raise KeyError(f"transition references unknown guard {name!r}") from exc
        guard(view, event)


def verify_event_binding(event: TradeEvent) -> None:
    """Fail closed unless the event is signed by the actor it claims.

    This is the state-machine-level identity check: a buyer cannot publish an
    event that says the seller did it, because the signature is checked against
    the *actor's* did:key (and the did:key carries the public key).
    """
    from agent_deal.events.envelope import verify_event_signature

    signer_did = getattr(event, "signer_did", "")
    actor = getattr(event, "actor", None)
    if not signer_did or not getattr(event, "actor_signature", ""):
        raise SigningRequiredError(
            f"event {getattr(event, 'event_id', '?')} is unsigned"
        )
    actor_did = str(actor.did) if actor is not None else ""
    if signer_did != actor_did:
        raise IdentityMismatchError(
            f"signer {signer_did} is not the claimed actor {actor_did}"
        )
    if not verify_event_signature(event):
        raise SignatureVerificationError(
            f"signature does not verify for {getattr(event, 'event_id', '?')}"
        )
