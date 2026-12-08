"""P0: canonical_json is deterministic, compact, and refuses float amounts."""

from __future__ import annotations

from datetime import datetime

import pytest

from agent_deal import CanonicalizationError, canonical_json


def test_returns_utf8_bytes() -> None:
    out = canonical_json({"a": 1})
    assert isinstance(out, bytes)
    assert out == b'{"a":1}'


def test_keys_are_sorted() -> None:
    assert canonical_json({"b": 1, "a": 2, "c": 3}) == b'{"a":2,"b":1,"c":3}'


def test_no_insignificant_whitespace() -> None:
    assert canonical_json({"a": [1, 2], "b": "x"}) == b'{"a":[1,2],"b":"x"}'


def test_non_ascii_is_not_escaped() -> None:
    assert canonical_json({"k": "中文"}) == '{"k":"中文"}'.encode()


def test_scalar_types_round_trip() -> None:
    assert canonical_json({"t": True, "f": False, "n": None}) == b'{"f":false,"n":null,"t":true}'


def test_tuple_and_list_encode_identically() -> None:
    assert canonical_json((1, 2)) == canonical_json([1, 2]) == b"[1,2]"


def test_insertion_order_does_not_matter() -> None:
    left = {"z": 1, "a": {"y": 2, "b": 3}}
    right = {"a": {"b": 3, "y": 2}, "z": 1}
    assert canonical_json(left) == canonical_json(right)


def test_is_deterministic_across_calls() -> None:
    obj = {"trade_id": "trd_1", "seq": 3, "payload": {"minor": 12000, "tags": ["a", "b"]}}
    first = canonical_json(obj)
    for _ in range(5):
        assert canonical_json(obj) == first


def test_money_as_integer_minor_units_is_accepted() -> None:
    encoded = canonical_json({"minor": 12000, "currency": "USD"})
    assert encoded == b'{"currency":"USD","minor":12000}'


@pytest.mark.parametrize("value", [0.0, 12.0, -0.5, 1e18, 1.5, 1e-9])
def test_float_is_rejected(value: float) -> None:
    # Money must be an integer count of minor units; floats are a bug, not a
    # rounding opportunity.
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json({"amount": value})
    assert excinfo.value.reason == "float_not_allowed"
    assert excinfo.value.path == "$.amount"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_number_is_rejected(value: float) -> None:
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json([value])
    assert excinfo.value.reason == "non_finite_number"
    assert excinfo.value.path == "$[0]"


def test_nested_float_is_rejected_with_a_usable_path() -> None:
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json({"payload": {"amount": 12.5}})
    assert excinfo.value.reason == "float_not_allowed"
    assert excinfo.value.path == "$.payload.amount"


def test_non_string_key_is_rejected() -> None:
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json({1: "x"})
    assert excinfo.value.reason == "non_string_key"


@pytest.mark.parametrize(
    ("value", "type_name"),
    [
        (b"bytes", "bytes"),
        ({1, 2}, "set"),
        (datetime(2026, 1, 1), "datetime"),
        (object(), "object"),
    ],
)
def test_unsupported_type_is_rejected(value: object, type_name: str) -> None:
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json({"v": value})
    assert excinfo.value.reason == f"unsupported_type:{type_name}"


def test_pathological_nesting_is_rejected() -> None:
    root: dict[str, object] = {}
    cursor = root
    for _ in range(200):
        child: dict[str, object] = {}
        cursor["k"] = child
        cursor = child
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json(root)
    assert excinfo.value.reason == "max_depth_exceeded"


def test_error_message_names_the_path() -> None:
    with pytest.raises(CanonicalizationError) as excinfo:
        canonical_json({"a": {"b": 1.0}})
    assert "$.a.b" in str(excinfo.value)
