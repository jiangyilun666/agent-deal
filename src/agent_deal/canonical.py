"""Canonical JSON: RFC 8785 (JCS) encoding, strict decoding.

Encoding follows **RFC 8785 JSON Canonicalization Scheme (JCS)**: object keys
are sorted by their **UTF-16 code units** (not code points), no insignificant
whitespace, UTF-8 output, and a deliberately narrow value set -- no floats, no
NaN/Infinity, no non-string keys.  Narrowing the number model is stricter than
JCS allows, and it is what makes a signature portable across languages.

Decoding mirrors the same narrowness (:func:`from_canonical_json`): duplicate
keys, floats and non-finite numbers are rejected instead of being silently
resolved, because every byte that reaches an event is hashed.

Decoding mirrors the same narrowness (:func:`from_canonical_json`): duplicate
keys, floats and non-finite numbers are rejected instead of being silently
resolved, because every byte that reaches an event is hashed.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from typing import Any

from .errors import CanonicalizationError, UnknownFieldError

__all__ = [
    "MAX_DEPTH",
    "canonical_json",
    "from_canonical_json",
    "strict_mapping",
]

#: Guard against pathological nesting (accidental cycles become depth errors,
#: which is a clearer failure than a RecursionError inside json.dumps).
MAX_DEPTH = 64


def canonical_json(obj: Any) -> bytes:
    """Serialize ``obj`` to canonical JSON and return UTF-8 encoded bytes.

    Args:
        obj: JSON-compatible value; mappings must have string keys.

    Returns:
        Deterministic bytes: equal inputs always produce identical output.

    Raises:
        CanonicalizationError: the value cannot be encoded canonically
            (float, NaN/Infinity, non-string key, unsupported type, too deep).
    """
    normalized = _normalize(obj, path="$", depth=0)
    text = json.dumps(
        _sort_jcs(normalized),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=False,  # we sort by UTF-16 code units ourselves (RFC 8785 §3.2.3)
        separators=(",", ":"),
    )
    return text.encode("utf-8")


def _utf16_key(key: str) -> bytes:
    """Sort key per RFC 8785: compare UTF-16 code units, big-endian."""
    return key.encode("utf-16-be")


def _sort_jcs(value: Any) -> Any:
    """Rebuild the tree with RFC 8785 key ordering."""
    if isinstance(value, Mapping):
        return {
            key: _sort_jcs(value[key])
            for key in sorted(value, key=_utf16_key)
        }
    if isinstance(value, list):
        return [_sort_jcs(item) for item in value]
    return value


def from_canonical_json(data: bytes | str) -> Any:
    """Decode canonical JSON strictly and return the plain Python value.

    Rejections (all as :class:`CanonicalizationError`):

    * duplicate object keys -- ``{"a":1,"a":2}`` has no canonical answer,
    * floats -- money and time are integers/strings here,
    * ``NaN`` / ``Infinity`` -- not valid JSON and not valid money,
    * malformed UTF-8 or malformed JSON.

    Note that decoding does **not** trust or verify a ``hash`` field: hashes are
    derived values and are recomputed by the objects that own them.
    """
    if isinstance(data, (bytes, bytearray)):
        try:
            text = bytes(data).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CanonicalizationError("invalid_utf8") from exc
    elif isinstance(data, str):
        text = data
    else:
        raise TypeError(f"from_canonical_json expects bytes or str, got {type(data).__name__}")

    try:
        return json.loads(
            text,
            object_pairs_hook=_object_pairs_hook,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
        )
    except json.JSONDecodeError as exc:
        raise CanonicalizationError(f"invalid_json:{exc.msg}", f"line {exc.lineno}") from exc


def strict_mapping(data: object, expected: frozenset[str], where: str) -> Mapping[str, Any]:
    """Assert ``data`` is a mapping with exactly the fields in ``expected``.

    ``unknown_field`` and ``missing_field`` both raise
    :class:`CanonicalizationError`, so a schema drift cannot slip through a
    ``dict.get`` default.
    """
    if not isinstance(data, Mapping):
        raise CanonicalizationError("expected_mapping", where)
    for key in data:
        if not isinstance(key, str):
            raise CanonicalizationError("non_string_key", where)

    keys = set(data)
    unknown = sorted(keys - expected)
    if unknown:
        raise UnknownFieldError(unknown[0], where)
    missing = sorted(expected - keys)
    if missing:
        raise CanonicalizationError(f"missing_field:{missing[0]}", where)
    return data


def _object_pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CanonicalizationError(f"duplicate_key:{key}", "$")
        result[key] = value
    return result


def _reject_float(text: str) -> Any:
    raise CanonicalizationError("float_not_allowed", f"<json:{text}>")


def _reject_constant(text: str) -> Any:
    raise CanonicalizationError("non_finite_number", f"<json:{text}>")


def _normalize(obj: Any, *, path: str, depth: int) -> Any:
    if depth > MAX_DEPTH:
        raise CanonicalizationError("max_depth_exceeded", path)

    # bool before int: bool is a subclass of int, and true/false are fine.
    if obj is None or isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, str):
        return obj
    if isinstance(obj, float):
        if not math.isfinite(obj):
            raise CanonicalizationError("non_finite_number", path)
        raise CanonicalizationError("float_not_allowed", path)
    if isinstance(obj, Mapping):
        normalized: dict[str, Any] = {}
        for key, value in obj.items():
            if not isinstance(key, str):
                raise CanonicalizationError("non_string_key", path)
            normalized[key] = _normalize(value, path=f"{path}.{key}", depth=depth + 1)
        return normalized
    if isinstance(obj, (list, tuple)):
        return [
            _normalize(value, path=f"{path}[{index}]", depth=depth + 1)
            for index, value in enumerate(obj)
        ]
    raise CanonicalizationError(f"unsupported_type:{type(obj).__name__}", path)
