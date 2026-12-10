"""T-STATE-MODEL: timestamps, terms, evidence refs and the state hash."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from agent_deal import CanonicalizationError
from agent_deal.models import (
    DID,
    Actor,
    Amount,
    ArtifactRef,
    EvidenceRef,
    PolicyRef,
    Role,
    TradeState,
    TradeStatus,
    TradeTerms,
    TradeView,
    format_event_time,
    parse_event_time,
)

NOW = datetime(2026, 12, 7, 12, 0, 0, 123456, tzinfo=UTC)
SHA = "a" * 64


_BUYER_DID = "did:key:z6MkomENxW5fgjs2vZoUbYmqPcPiUF4abFGTtuKqJ5eerbB9"
_SELLER_DID = "did:key:z6MkjvmQkbd8bo8ofJsGUdw3CDNey6Q2ZPhfhV7fApi4Rfww"

def make_terms(**overrides: object) -> TradeTerms:
    params: dict[str, object] = {
        "title": "implement rate limiter",
        "amount": Amount(12000, "USD"),
        "dispute_window": timedelta(hours=24),
        "verification_timeout": timedelta(hours=24),
        "settlement_timeout": timedelta(hours=72),
        "arbitration_timeout": timedelta(hours=72),
        "verification_policy": PolicyRef("tests.report", "1.0.0", {"max_failures": 0}),
        "arbitration_policy": PolicyRef("evidence.weight", "1.0.0"),
        "required_evidence_kinds": ("test_report",),
    }
    params.update(overrides)
    return TradeTerms(**params)  # type: ignore[arg-type]


def make_view(**overrides: object) -> TradeView:
    params: dict[str, object] = {
        "trade_id": "trd_0001",
        "status": TradeStatus.DELIVERED,
        "version": 3,
        "terms": make_terms(),
        "buyer": Actor(Role.BUYER, DID.parse(_BUYER_DID)),
        "seller": Actor(Role.SELLER, DID.parse(_SELLER_DID)),
        "reserved_minor": 12000,
        "released_minor": 0,
        "refunded_minor": 0,
        "created_at": NOW,
        "updated_at": NOW + timedelta(hours=1),
        "delivered_at": NOW + timedelta(hours=1),
        "evidence": (EvidenceRef("evd_1", "test_report"),),
    }
    params.update(overrides)
    return TradeView(**params)  # type: ignore[arg-type]


# --- event timestamps -----------------------------------------------------


def test_event_time_round_trip_keeps_microseconds() -> None:
    text = format_event_time(NOW)
    assert text == "2026-12-07T12:00:00.123456Z"
    assert parse_event_time(text) == NOW


def test_event_time_formats_as_utc_regardless_of_input_offset() -> None:
    shanghai = timezone(timedelta(hours=8))
    aware = datetime(2026, 12, 7, 20, 0, 0, 0, tzinfo=shanghai)
    text = format_event_time(aware)
    assert text == "2026-12-07T12:00:00.000000Z"
    assert text.endswith("Z")
    assert parse_event_time(text) == aware


def test_format_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        format_event_time(datetime(2026, 1, 1))


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-07T12:00:00Z",  # no microseconds
        "2026-12-07T12:00:00.123456+00:00",  # offset instead of Z
        "2026-12-07T12:00:00.123456z",  # lowercase z
        "2026-12-07 12:00:00.123456Z",  # space separator
        "2026-12-07T12:00:00.123456Z\n",  # trailing newline
        "not a timestamp",
        "",
    ],
)
def test_parse_is_strict(text: str) -> None:
    with pytest.raises(ValueError, match="must match"):
        parse_event_time(text)


def test_parse_rejects_non_str() -> None:
    with pytest.raises(TypeError):
        parse_event_time(123)  # type: ignore[arg-type]


# --- terms ----------------------------------------------------------------


def test_terms_round_trip() -> None:
    terms = make_terms(delivery_deadline=NOW + timedelta(days=1), metadata={"k": "v"})
    decoded = TradeTerms.from_dict(terms.to_dict())
    assert decoded == terms
    assert decoded.to_dict() == terms.to_dict()


def test_terms_dedupe_required_evidence_kinds() -> None:
    terms = make_terms(required_evidence_kinds=("log", "test_report", "log"))
    assert terms.required_evidence_kinds == ("log", "test_report")


@pytest.mark.parametrize(
    ("field_name", "bad", "error"),
    [
        ("title", "", ValueError),
        ("title", "x" * 201, ValueError),
        ("dispute_window", timedelta(0), ValueError),
        ("dispute_window", timedelta(microseconds=1), ValueError),
        ("amount", 12000, TypeError),
        ("verification_policy", "tests.report", TypeError),
        ("required_evidence_kinds", ("",), ValueError),
    ],
)
def test_terms_validation(field_name: str, bad: object, error: type[Exception]) -> None:
    with pytest.raises(error):
        make_terms(**{field_name: bad})


def test_terms_reject_naive_deadline() -> None:
    with pytest.raises(ValueError):
        make_terms(delivery_deadline=datetime(2026, 1, 1))


def test_terms_metadata_is_frozen() -> None:
    terms = make_terms(metadata={"a": 1})
    with pytest.raises(TypeError):
        terms.metadata["a"] = 2  # type: ignore[index]


def test_terms_reject_unknown_wire_field() -> None:
    payload = make_terms().to_dict()
    payload["extra"] = 1
    with pytest.raises(CanonicalizationError, match="unknown_field"):
        TradeTerms.from_dict(payload)


# --- policies, artifacts, evidence ---------------------------------------


def test_policy_ref_round_trip_and_freeze() -> None:
    ref = PolicyRef("tests.report", "1.0.0", {"max_failures": 0})
    assert PolicyRef.from_dict(ref.to_dict()) == ref
    with pytest.raises(TypeError):
        ref.config["max_failures"] = 1  # type: ignore[index]


@pytest.mark.parametrize("bad_path", ["../etc/passwd", "/abs/path", "C:/x", "", "a/../../b"])
def test_artifact_path_traversal_is_rejected(bad_path: str) -> None:
    with pytest.raises(ValueError):
        ArtifactRef(path=bad_path, sha256=SHA, size_bytes=1)


def test_artifact_requires_sha256_digest() -> None:
    with pytest.raises(ValueError):
        ArtifactRef(path="src/x.py", sha256="not-a-hash")


def test_artifact_round_trip() -> None:
    ref = ArtifactRef(path="src/x.py", sha256=SHA, size_bytes=10, media_type="text/x-python")
    assert ArtifactRef.from_dict(ref.to_dict()) == ref


def test_evidence_ref_requires_non_empty_ids() -> None:
    with pytest.raises(ValueError):
        EvidenceRef("", "log")
    with pytest.raises(ValueError):
        EvidenceRef("evd_1", " ")


# --- state hash -----------------------------------------------------------


def test_state_hash_is_deterministic_for_equal_content() -> None:
    left = make_view()
    right = make_view()
    assert left == right
    assert left.state_hash == right.state_hash
    assert len(left.state_hash) == 64


def test_state_hash_ignores_injected_value() -> None:
    # state_hash is derived; a caller cannot pin a wrong hash.
    view = make_view(state_hash="f" * 64)
    assert view.state_hash == make_view().state_hash
    assert view.state_hash != "f" * 64


@pytest.mark.parametrize(
    "change",
    [
        {"status": TradeStatus.VERIFIED},
        {"version": 4},
        {"reserved_minor": 12001},
        {"released_minor": 500},
        {"refunded_minor": 500},
        {"outcome": "refund"},
        {"trade_id": "trd_0002"},
        {"delivered_at": NOW + timedelta(hours=2)},
        {"updated_at": NOW + timedelta(hours=2)},
        {"evidence": ()},
        {"buyer": Actor(Role.BUYER, DID.parse(_SELLER_DID))},
        {"terms": make_terms(title="different")},
    ],
)
def test_changing_any_field_changes_the_hash(change: dict[str, object]) -> None:
    base = make_view()
    mutated = replace(base, **change)
    assert mutated.state_hash != base.state_hash


def test_state_hash_is_json_deterministic_projection() -> None:
    from agent_deal.canonical import canonical_json
    from agent_deal.hashing import sha256_hex

    view = make_view()
    assert view.state_hash == sha256_hex(canonical_json(view.projection()))
    assert "state_hash" not in view.projection()


def test_view_is_frozen() -> None:
    view = make_view()
    with pytest.raises(FrozenInstanceError):
        view.status = TradeStatus.SETTLED  # type: ignore[misc]


def test_state_to_view_carries_derived_fields() -> None:
    state = TradeState(
        trade_id="trd_0001",
        status=TradeStatus.DELIVERED,
        terms=make_terms(),
        buyer=Actor(Role.BUYER, DID.parse(_BUYER_DID)),
        seller=Actor(Role.SELLER, DID.parse(_SELLER_DID)),
        version=3,
        created_at=NOW,
        updated_at=NOW + timedelta(hours=1),
        reserved_minor=12000,
        delivered_at=NOW + timedelta(hours=1),
        evidence=(EvidenceRef("evd_1", "test_report"),),
    )
    view = state.to_view()
    assert view.trade_id == state.trade_id
    assert view.version == 3
    assert view.state_hash == make_view().state_hash
