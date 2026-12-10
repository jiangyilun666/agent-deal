"""T-SIGN-ENFORCE: fail-closed signing and actor binding."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from agent_deal import EventDraft, IdentityMismatchError, SigningRequiredError, sign_event
from agent_deal.events.envelope import verify_event_signature
from agent_deal.machine.guards import verify_event_binding
from tests.factories import (
    BUYER,
    BUYER_DID,
    SELLER,
    SELLER_DID,
    SIGNERS,
    TRADE_ID,
    make_terms,
    proposed_payload,
)
from tests.test_engine import make_engine


def _draft(actor=BUYER) -> EventDraft:
    from datetime import UTC, datetime

    return EventDraft(
        event_id="evt_1",
        trade_id=TRADE_ID,
        seq=1,
        event_type="TradeProposed",
        actor=actor,
        payload=proposed_payload(),
        created_at=datetime(2024, 1, 1, tzinfo=UTC),
        command_id="p",
    )


def test_engine_refuses_to_write_without_a_key() -> None:
    tmp = Path(tempfile.mkdtemp())
    engine, store, *_rest = make_engine(tmp)
    engine._signers = {}
    with pytest.raises(SigningRequiredError):
        engine.propose(
            trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
            terms=make_terms(required_evidence_kinds=()), command_id="p",
        )
    assert store.list_trades() == []


def test_bound_event_passes_the_guard() -> None:
    event = sign_event(_draft(), SIGNERS[BUYER_DID]).to_event()
    assert event.signer_did == BUYER_DID
    verify_event_binding(event)


def test_signing_as_the_wrong_actor_is_rejected() -> None:
    # the seller's key signs an event that claims the buyer
    forged = sign_event(_draft(actor=BUYER), SIGNERS[SELLER_DID]).to_event()
    with pytest.raises(IdentityMismatchError):
        verify_event_binding(forged)


def test_unsigned_event_is_rejected_by_the_guard() -> None:
    with pytest.raises(SigningRequiredError):
        verify_event_binding(_draft().to_event())


def test_tampered_signature_is_rejected() -> None:
    from dataclasses import replace

    from agent_deal import SignatureVerificationError

    event = sign_event(_draft(), SIGNERS[BUYER_DID]).to_event()
    forged = replace(event, actor_signature="0" * 128)
    assert not verify_event_signature(forged)
    with pytest.raises(SignatureVerificationError):
        verify_event_binding(forged)


def test_every_engine_event_carries_a_signature() -> None:
    tmp = Path(tempfile.mkdtemp())
    engine, store, *_rest = make_engine(tmp)
    engine.propose(
        trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
        terms=make_terms(required_evidence_kinds=()), command_id="p",
    )
    engine.fund(trade_id=TRADE_ID, actor=BUYER, command_id="f")
    for event in store.load_events(TRADE_ID):
        assert event.signer_did == str(event.actor.did)
        assert verify_event_signature(event)
        verify_event_binding(event)
