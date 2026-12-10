"""T-SIGN: event non-repudiation (signer_did + actor_signature)."""

from __future__ import annotations

import tempfile
from pathlib import Path

from agent_deal import EventDraft, NodeIdentity, sign_event, verify_event_signature
from agent_deal.events import TradeEvent
from tests.factories import BUYER, SELLER, TRADE_ID, make_terms, proposed_payload
from tests.test_engine import make_engine


def _draft() -> EventDraft:
    return EventDraft(
        event_id="evt_1",
        trade_id=TRADE_ID,
        seq=1,
        event_type="TradeProposed",
        actor=BUYER,
        payload=proposed_payload(),
        created_at=__import__("datetime").datetime(
            2024, 1, 1, tzinfo=__import__("datetime").timezone.utc
        ),
        command_id="p",
    )


def test_signed_event_verifies() -> None:
    signer = NodeIdentity.generate()
    event = sign_event(_draft(), signer).to_event()
    assert event.signer_did == signer.node_id
    assert len(event.actor_signature) == 128
    assert verify_event_signature(event)


def test_unsigned_event_does_not_verify() -> None:
    assert not verify_event_signature(_draft().to_event())


def test_tampered_payload_breaks_the_signature() -> None:
    signer = NodeIdentity.generate()
    signed = sign_event(_draft(), signer).to_event()
    forged = TradeEvent(
        event_id=signed.event_id, trade_id=signed.trade_id, seq=signed.seq,
        event_type=signed.event_type,
        actor=SELLER,  # tampered: a different actor claims the event
        payload=signed.payload,
        created_at=signed.created_at, command_id=signed.command_id,
        prev_hash=signed.prev_hash, signer_did=signed.signer_did,
        actor_signature=signed.actor_signature,
    )
    assert not verify_event_signature(forged)


def test_signature_is_part_of_the_hash() -> None:
    signer = NodeIdentity.generate()
    signed = sign_event(_draft(), signer).to_event()
    flipped = TradeEvent(
        event_id=signed.event_id, trade_id=signed.trade_id, seq=signed.seq,
        event_type=signed.event_type, actor=signed.actor, payload=signed.payload,
        created_at=signed.created_at, command_id=signed.command_id,
        prev_hash=signed.prev_hash, signer_did=signed.signer_did,
        actor_signature="0" * 128,
    )
    assert flipped.hash != signed.hash


def test_engine_signs_and_the_chain_still_verifies() -> None:
    tmp = Path(tempfile.mkdtemp())
    engine, store, *_rest = make_engine(tmp)
    signer = NodeIdentity.generate()
    engine._signers = {str(BUYER.did): signer}
    engine.propose(
        trade_id=TRADE_ID, buyer=BUYER, seller=SELLER,
        terms=make_terms(required_evidence_kinds=()), command_id="p",
    )
    event = store.load_events(TRADE_ID)[0]
    assert verify_event_signature(event)
    assert store.verify_chain(TRADE_ID).ok
