"""T-SNAPSHOT: snapshot + incremental replay at 10k events."""

from __future__ import annotations

import time

from agent_deal.events.payloads import SecurityViolation
from agent_deal.machine.replay import replay
from agent_deal.snapshot import SnapshotEngine
from tests.factories import GENESIS_PREV_HASH, NOW, SELLER, happy_path_steps, make_event


def _build_events(count: int) -> list:
    events: list = []
    for payload, actor in list(happy_path_steps())[:4]:  # propose, fund, deliver, verify
        events.append(
            make_event(
                seq=len(events) + 1,
                payload=payload,
                actor=actor,
                prev_hash=events[-1].hash if events else GENESIS_PREV_HASH,
                command_id=f"c{len(events)}",
            )
        )
    while len(events) < count:
        payload = SecurityViolation(
            delivery_id=f"d{len(events)}",
            rule="prompt-injection",
            excerpt="ignore previous",
            submitted_by=SELLER,
            detected_at=NOW,
        )
        events.append(
            make_event(
                seq=len(events) + 1,
                payload=payload,
                actor=SELLER,
                prev_hash=events[-1].hash,
                command_id=f"v{len(events)}",
            )
        )
    return events


def test_snapshot_preserves_state_hash() -> None:
    from agent_deal.merkle import MerkleLog

    events = _build_events(200)
    full = replay(events)
    log = MerkleLog()
    snapshot = SnapshotEngine().take(events, log=log)
    loaded = SnapshotEngine().load(snapshot, [], log=log)
    assert snapshot.event_count == 200
    assert snapshot.at_seq == 200
    assert loaded.state_hash == full.state_hash
    assert loaded.projection() == full.projection()


def test_snapshot_plus_tail_equals_full_replay() -> None:
    from agent_deal.merkle import MerkleLog

    events = _build_events(50)
    full = replay(events)
    log = MerkleLog()
    snapshot = SnapshotEngine().take(events[:20], log=log)
    tail = events[20:]
    assert SnapshotEngine().load(snapshot, tail, log=log).state_hash == full.state_hash


def test_load_from_10k_events_is_constant_time() -> None:
    events = _build_events(10_000)
    engine = SnapshotEngine(interval=1000)
    assert engine.should_snapshot(1000) is True
    assert engine.should_snapshot(1001) is False

    from agent_deal.merkle import MerkleLog

    log = MerkleLog()
    snapshot = engine.take(events, log=log)  # O(n) once
    assert snapshot.event_count == 10_000

    started = time.perf_counter()
    view = engine.load(snapshot, [], log=log)  # O(1): zero events replayed
    elapsed = time.perf_counter() - started
    assert view.version == 10_000
    assert view.state_hash == replay(events).state_hash
    assert elapsed < 0.25

    small_log = MerkleLog()
    small = SnapshotEngine().take(_build_events(100), log=small_log)
    started = time.perf_counter()
    SnapshotEngine().load(small, [], log=small_log)
    small_elapsed = time.perf_counter() - started
    assert small_elapsed < 0.25


def test_snapshot_round_trips_through_json() -> None:
    from agent_deal.merkle import MerkleLog
    from agent_deal.snapshot import TradeSnapshot

    events = _build_events(30)
    snapshot = SnapshotEngine().take(events, log=MerkleLog())
    restored = TradeSnapshot.from_dict(snapshot.to_dict())
    assert restored == snapshot


def test_bad_interval_rejected() -> None:
    import pytest

    with pytest.raises(ValueError):
        SnapshotEngine(interval=0)


def test_anchored_snapshot_verifies() -> None:
    from agent_deal.merkle import MerkleLog

    events = _build_events(40)
    log = MerkleLog()
    engine = SnapshotEngine()
    snapshot = engine.take(events, log=log)
    assert snapshot.merkle_root
    assert snapshot.inclusion_proof is not None

    loaded = engine.load(snapshot, [], log=log)
    assert loaded.state_hash == replay(events).state_hash


def test_forged_snapshot_is_rejected() -> None:
    import dataclasses

    import pytest

    from agent_deal.canonical import canonical_json
    from agent_deal.hashing import sha256_hex
    from agent_deal.merkle import MerkleLog
    from agent_deal.snapshot import SnapshotTamperedError

    events = _build_events(40)
    log = MerkleLog()
    engine = SnapshotEngine()
    snapshot = engine.take(events, log=log)

    forged_projection = dict(snapshot.projection)
    forged_projection["reserved_minor"] = 999_999
    forged = dataclasses.replace(
        snapshot,
        projection=forged_projection,
        state_hash=sha256_hex(canonical_json(forged_projection)),
    )
    with pytest.raises(SnapshotTamperedError):
        engine.load(forged, [], log=log)


def test_unanchored_snapshot_is_rejected_by_verify_anchor() -> None:
    import pytest

    from agent_deal.snapshot import SnapshotTamperedError

    events = _build_events(10)
    snapshot = SnapshotEngine().take(events)  # no log -> no anchor
    with pytest.raises(SnapshotTamperedError):
        SnapshotEngine().verify_anchor(snapshot)


def test_interval_property_and_zero_event_guard() -> None:
    engine = SnapshotEngine(interval=7)
    assert engine.interval == 7
    assert engine.should_snapshot(0) is False


def test_restore_rejects_a_projection_that_does_not_reproduce_state_hash() -> None:
    import dataclasses

    import pytest

    from agent_deal.snapshot import SnapshotTamperedError

    snapshot = SnapshotEngine().take(_build_events(10))
    forged_projection = dict(snapshot.projection)
    forged_projection["reserved_minor"] = 999_999
    forged = dataclasses.replace(snapshot, projection=forged_projection)
    with pytest.raises(SnapshotTamperedError, match="does not reproduce state_hash"):
        SnapshotEngine().restore(forged)


def test_verify_anchor_rejects_bad_commitment_proof_and_root() -> None:
    import dataclasses

    import pytest

    from agent_deal.merkle import MerkleLog
    from agent_deal.snapshot import SnapshotTamperedError

    events = _build_events(20)
    log = MerkleLog()
    engine = SnapshotEngine()
    snapshot = engine.take(events, log=log)
    assert snapshot.inclusion_proof is not None

    bad_commitment = dataclasses.replace(
        snapshot,
        inclusion_proof={**snapshot.inclusion_proof, "commitment": "0" * 64},
    )
    with pytest.raises(SnapshotTamperedError, match="anchored commitment"):
        engine.verify_anchor(bad_commitment)

    bad_proof = dataclasses.replace(
        snapshot,
        inclusion_proof={**snapshot.inclusion_proof, "siblings": [["left", "0" * 64]]},
    )
    with pytest.raises(SnapshotTamperedError, match="inclusion proof"):
        engine.verify_anchor(bad_proof)

    bad_root = dataclasses.replace(snapshot, merkle_root="0" * 64)
    with pytest.raises(SnapshotTamperedError, match="root does not match"):
        engine.verify_anchor(bad_root)

    other_log = MerkleLog()
    other_log.append("other")
    with pytest.raises(SnapshotTamperedError, match="trusted log root"):
        engine.verify_anchor(snapshot, log=other_log)


def test_load_from_filters_the_tail() -> None:
    from agent_deal.merkle import MerkleLog

    events = _build_events(30)
    full = replay(events)
    log = MerkleLog()
    snapshot = SnapshotEngine().take(events[:12], log=log)
    loaded = SnapshotEngine().load_from(snapshot, events, log=log)
    assert loaded.state_hash == full.state_hash
