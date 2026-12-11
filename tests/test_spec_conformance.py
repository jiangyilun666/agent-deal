"""Mechanical conformance checks for the draft language-agnostic spec.

``spec/`` is the cross-component contract; it is only credible if the reference
implementation keeps the JSON Schemas and the golden vectors in lock-step. These
tests load ``spec/conformance-tests/cases.json``, validate every fixture against
the matching schema, re-check the signatures / digests with the reference code,
and assert the expected policy-hint mapping.

They deliberately implement the small JSON-Schema subset they need instead of
adding a runtime dependency: the project stays zero-dependency, and the test
fails loudly if the schemas grow a keyword the validator does not understand.
"""

from __future__ import annotations

import copy
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from agent_deal.canonical import canonical_json
from agent_deal.models.did import DID

SPEC_DIR = Path(__file__).resolve().parents[1] / "spec"
CONFORMANCE_DIR = SPEC_DIR / "conformance-tests"
ENVELOPE_SCHEMA = SPEC_DIR / "attestation-envelope.schema.json"
HINT_SCHEMA = SPEC_DIR / "policy-hint.schema.json"
CASES = CONFORMANCE_DIR / "cases.json"

# Keywords the mini validator understands. Unknown keywords are a test failure,
# so a schema change cannot silently weaken the checks below.
SUPPORTED_KEYWORDS = frozenset(
    {
        "$id",
        "$schema",
        "additionalProperties",
        "const",
        "description",
        "enum",
        "format",
        "items",
        "minLength",
        "pattern",
        "properties",
        "required",
        "title",
        "type",
        "uniqueItems",
    }
)

_TYPE_CHECKS: dict[str, tuple[type, ...]] = {
    "array": (list,),
    "boolean": (bool,),
    "integer": (int,),
    "number": (int, float),
    "object": (dict,),
    "string": (str,),
}


def _load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _wrong_type(instance: Any, expected: str) -> bool:
    if expected in ("integer", "number") and isinstance(instance, bool):
        return True
    return not isinstance(instance, _TYPE_CHECKS[expected])


def _validate(instance: Any, schema: dict[str, Any], path: str = "$") -> list[str]:
    """Return a list of human-readable validation errors (empty means valid)."""

    errors: list[str] = []
    unknown = set(schema) - SUPPORTED_KEYWORDS
    assert not unknown, f"{path}: validator lacks support for {sorted(unknown)}"

    expected_type = schema.get("type")
    if expected_type is not None:
        if _wrong_type(instance, expected_type):
            return [f"{path}: expected {expected_type}, got {type(instance).__name__}"]

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}, got {instance!r}")

    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: {instance!r} is not one of {schema['enum']!r}")

    if isinstance(instance, str):
        if "minLength" in schema and len(instance) < schema["minLength"]:
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema and re.search(schema["pattern"], instance) is None:
            errors.append(f"{path}: does not match {schema['pattern']!r}")
        if schema.get("format") == "date-time":
            try:
                datetime.fromisoformat(instance.replace("Z", "+00:00"))
            except ValueError:
                errors.append(f"{path}: not a valid RFC 3339 date-time: {instance!r}")

    if isinstance(instance, dict):
        properties = schema.get("properties", {})
        for name in schema.get("required", []):
            if name not in instance:
                errors.append(f"{path}: missing required property {name!r}")
        for name, value in instance.items():
            if name in properties:
                errors.extend(_validate(value, properties[name], f"{path}.{name}"))
            elif schema.get("additionalProperties", True) is False:
                errors.append(f"{path}: additional property {name!r} is not allowed")

    if isinstance(instance, list):
        if schema.get("uniqueItems") and len(instance) != len({json.dumps(i) for i in instance}):
            errors.append(f"{path}: array items are not unique")
        item_schema = schema.get("items")
        if item_schema is not None:
            for index, item in enumerate(instance):
                errors.extend(_validate(item, item_schema, f"{path}[{index}]"))

    return errors


def _assert_valid(instance: Any, schema: dict[str, Any], label: str) -> None:
    errors = _validate(instance, schema)
    assert not errors, f"{label} should be schema-valid, got: {errors}"


def _assert_invalid(instance: Any, schema: dict[str, Any], label: str) -> list[str]:
    errors = _validate(instance, schema)
    assert errors, f"{label} should be schema-invalid"
    return errors


def _verify_envelope_signature(envelope: dict[str, Any]) -> bool:
    payload = canonical_json({k: v for k, v in envelope.items() if k != "signature"})
    return DID.parse(envelope["issuer_did"]).verify(payload, bytes.fromhex(envelope["signature"]))


def _reduce_to_root(glob: str) -> str:
    """Reduce a hint path to its non-glob parent, rooted at /workspace."""

    parts: list[str] = []
    for segment in glob.split("/"):
        if any(char in segment for char in "*?["):
            break
        parts.append(segment)
    relative = "/".join(part for part in parts if part) or "."
    if relative in ("", "."):
        return "/workspace"
    return "/workspace/" + relative


def _apply_hint(hint: dict[str, Any]) -> dict[str, Any]:
    denied = set(hint["denied_capabilities"])
    return {
        "network_enabled": bool(hint["network"]["enabled"]) and "network" not in denied,
        "shell_enabled": bool(hint["shell"]["enabled"]) and "shell" not in denied,
        "read_roots": []
        if "file_read" in denied
        else [_reduce_to_root(path) for path in hint["filesystem"]["read_only"]],
        "write_roots": []
        if "file_write" in denied
        else [_reduce_to_root(path) for path in hint["filesystem"]["write"]],
    }


def _load_case(case: dict[str, Any]) -> dict[str, Any]:
    path = CONFORMANCE_DIR / case["file"]
    assert path.is_file(), f"cases.json references a missing fixture: {path.name}"
    return _load(path)


def _envelope_cases() -> list[dict[str, Any]]:
    return _load(CASES)["envelope_cases"]


def _hint_cases() -> list[dict[str, Any]]:
    return _load(CASES)["policy_hint_cases"]


def test_spec_is_marked_draft() -> None:
    """The spec admits it is a draft: single implementation, external adopters 0."""

    assert _load(CASES)["spec_version"] == "0.1.0"
    spec_readme = (SPEC_DIR / "README.md").read_text(encoding="utf-8")
    assert "Draft Interop Spec (v0.1)" in spec_readme
    assert "Spec 1.0" not in spec_readme
    for schema_path in (ENVELOPE_SCHEMA, HINT_SCHEMA):
        schema = _load(schema_path)
        assert schema["$id"].startswith("https://github.com/jiangyilun666/agent-deal/spec/0.1/"), (
            schema["$id"]
        )


def test_cases_index_matches_fixtures_on_disk() -> None:
    referenced = {case["file"] for case in _envelope_cases() + _hint_cases()}
    present = {path.name for path in CONFORMANCE_DIR.glob("*.json")} - {"cases.json"}
    assert referenced == present


@pytest.mark.parametrize("case", _envelope_cases(), ids=lambda case: case["file"])
def test_envelope_vectors(case: dict[str, Any]) -> None:
    schema = _load(ENVELOPE_SCHEMA)
    envelope = _load_case(case)
    expected = case["expected"]

    # Every envelope fixture is schema-valid; the negative cases fail later in
    # the verification pipeline (signature / artifact digest).
    _assert_valid(envelope, schema, case["file"])
    signature_ok = _verify_envelope_signature(envelope)
    artifact_matches = "delivery_manifest_sha256" not in case or (
        envelope["artifact_sha256"] == case["delivery_manifest_sha256"]
    )

    if expected["valid"]:
        assert signature_ok
        assert artifact_matches
        assert envelope["artifact_sha256"] == expected["artifact_sha256"]
    else:
        assert not (signature_ok and artifact_matches)
        assert expected["reason"] in {"bad_attestation_signature", "artifact_digest_mismatch"}


def test_envelope_schema_rejects_missing_and_extra_fields() -> None:
    schema = _load(ENVELOPE_SCHEMA)
    envelope = _load(CONFORMANCE_DIR / "envelope-valid.json")

    missing = copy.deepcopy(envelope)
    del missing["signature"]
    assert any(
        "missing required property" in err for err in _assert_invalid(missing, schema, "missing")
    )

    extra = copy.deepcopy(envelope)
    extra["receipt_verdict"] = "allow"
    assert any("additional property" in err for err in _assert_invalid(extra, schema, "extra"))

    bad_signature = copy.deepcopy(envelope)
    bad_signature["signature"] = "AB" * 64
    assert any(
        "does not match" in err for err in _assert_invalid(bad_signature, schema, "uppercase")
    )


@pytest.mark.parametrize("case", _hint_cases(), ids=lambda case: case["file"])
def test_policy_hint_vectors(case: dict[str, Any]) -> None:
    schema = _load(HINT_SCHEMA)
    hint = _load_case(case)
    expected = case["expected"]

    if expected["valid"]:
        _assert_valid(hint, schema, case["file"])
        assert hint["version"] == 1
        assert _apply_hint(hint) == {
            key: expected[key]
            for key in ("network_enabled", "shell_enabled", "read_roots", "write_roots")
        }
    else:
        errors = _assert_invalid(hint, schema, case["file"])
        assert any("const 1" in error for error in errors), errors
        assert expected["reason"] == "unsupported version"


def test_policy_hint_schema_rejects_missing_and_extra_fields() -> None:
    schema = _load(HINT_SCHEMA)
    hint = _load(CONFORMANCE_DIR / "policy-hint-valid.json")

    missing = copy.deepcopy(hint)
    del missing["denied_capabilities"]
    assert any(
        "missing required property" in err for err in _assert_invalid(missing, schema, "missing")
    )

    extra = copy.deepcopy(hint)
    extra["mounts"] = []
    assert any("additional property" in err for err in _assert_invalid(extra, schema, "extra"))

    duplicate = copy.deepcopy(hint)
    duplicate["denied_capabilities"] = ["network", "network"]
    assert any("not unique" in err for err in _assert_invalid(duplicate, schema, "duplicate"))


def test_denied_capabilities_override_enabled_flags() -> None:
    hint = _load(CONFORMANCE_DIR / "policy-hint-denied.json")
    applied = _apply_hint(hint)
    assert hint["network"]["enabled"] is True and hint["shell"]["enabled"] is True
    assert applied["network_enabled"] is False
    assert applied["shell_enabled"] is False
    assert applied["read_roots"] == []
    assert applied["write_roots"] == []
