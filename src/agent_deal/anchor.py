"""Offline anchor files: a Merkle root plus a signed tree head (``STH``).

:mod:`agent_deal.snapshot` anchors a projection to a local Merkle log, but that
proves nothing to a third party -- the operator owns the log *and* the proof.
An **anchor file** is the portable artefact the operator hands out instead:

* ``leaves`` -- one ``(event_hash, state_hash)`` pair per applied event, i.e.
  what the trade looked like after every single event;
* ``merkle_root`` -- the RFC 6962 root those leaves hash up to;
* ``sth`` -- a *signed tree head*: the root + size + timestamp, signed with
  Ed25519 by a ``did:key``, so the signer is self-certifying.

Verification re-derives the root from the leaves and checks the signature, with
**no database, no network and no trust in the exporter**: if one byte of a
``state_hash`` is edited, the leaf changes, the root changes, and the file no
longer reproduces the root the signer committed to.

Schema ``agent-deal/anchor/v1`` (see ``.team/INTEGRATION_CONTRACT.md`` section B)::

    {"schema": "agent-deal/anchor/v1",
     "trade_id": "trd_1",
     "exported_at": "2024-01-01T00:00:00.000000Z",
     "leaves": [{"seq": 1, "event_hash": "<64 hex>", "state_hash": "<64 hex>"}],
     "merkle_root": "<64 hex>",
     "tree_size": 1,
     "sth": {"schema": "agent-deal/sth/v1", "trade_id": "trd_1",
             "tree_size": 1, "merkle_root": "<64 hex>",
             "timestamp": "2024-01-01T00:00:00.000000Z",
             "signer_did": "did:key:...", "signature": "<128 hex>"}}
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from agent_deal.canonical import canonical_json
from agent_deal.events.envelope import TradeEvent
from agent_deal.machine.replay import replay_snapshots
from agent_deal.merkle import MerkleLog
from agent_deal.models.did import DID, DIDError

__all__ = [
    "ANCHOR_SCHEMA",
    "STH_SCHEMA",
    "AnchorSigner",
    "AnchorVerificationError",
    "commitment",
    "export_anchor",
    "verify_anchor_file",
]

ANCHOR_SCHEMA = "agent-deal/anchor/v1"
STH_SCHEMA = "agent-deal/sth/v1"

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HEX128 = re.compile(r"^[0-9a-f]{128}$")


class AnchorVerificationError(ValueError):
    """An anchor file does not prove what it claims.

    Raised internally by the individual checks; :func:`verify_anchor_file` turns
    it into ``{"ok": False, "reason": ...}`` and never lets it reach a caller.
    """


class AnchorSigner(Protocol):
    """What :func:`export_anchor` needs: a signer that names itself with a DID."""

    @property
    def did(self) -> DID:
        """The signer's ``did:key`` (carried into the STH)."""
        ...

    def sign(self, data: bytes) -> bytes:
        """Return the 64-byte Ed25519 signature of ``data``."""
        ...


def commitment(event_hash: str, state_hash: str) -> str:
    """The anchored leaf payload, byte-identical to ``TradeSnapshot.commitment``."""
    return f"{event_hash}:{state_hash}"


def _sth_signing_bytes(fields: Mapping[str, object]) -> bytes:
    """The exact bytes the STH signature covers: five fields, canonical JSON."""
    return canonical_json(
        {
            "schema": fields["schema"],
            "trade_id": fields["trade_id"],
            "tree_size": fields["tree_size"],
            "merkle_root": fields["merkle_root"],
            "timestamp": fields["timestamp"],
        }
    )


def export_anchor(
    trade_id: str,
    events: Sequence[TradeEvent],
    *,
    signer: AnchorSigner,
    timestamp: str,
) -> dict[str, Any]:
    """Build the ``agent-deal/anchor/v1`` document for one trade.

    Every event contributes one leaf: its hash paired with the ``state_hash``
    the trade had *after* that event (the same construction
    :class:`agent_deal.snapshot.TradeSnapshot` uses).  The STH signs the root so
    a verifier only has to reproduce it.

    Args:
        trade_id: the trade the anchor is about (also carried inside the STH).
        events: the trade's event stream, in ``seq`` order; must not be empty.
        signer: the anchoring identity -- its ``did`` goes into the STH.
        timestamp: ISO-8601 string (``YYYY-MM-DDTHH:MM:SS.ffffffZ``); strings
            only, because the canonical encoder rejects floats.

    Returns:
        The anchor document as a plain dict (deterministic for equal inputs).

    Raises:
        ValueError: the event stream is empty.
        EventStreamError: the stream does not replay (gap, broken chain, ...).
    """
    stream = list(events)
    if not stream:
        raise ValueError("cannot anchor an empty event stream")
    views = replay_snapshots(stream)

    commitments: list[str] = []
    leaves: list[dict[str, Any]] = []
    for event, view in zip(stream, views, strict=True):
        commitments.append(commitment(event.hash, view.state_hash))
        leaves.append(
            {"seq": event.seq, "event_hash": event.hash, "state_hash": view.state_hash}
        )

    log = MerkleLog()
    log.append_many(commitments)
    root = log.root
    tree_size = len(leaves)

    sth: dict[str, Any] = {
        "schema": STH_SCHEMA,
        "trade_id": trade_id,
        "tree_size": tree_size,
        "merkle_root": root,
        "timestamp": timestamp,
    }
    # The signature covers exactly those five fields; the two fields added
    # below are not part of the signed payload.
    sth["signer_did"] = str(signer.did)
    sth["signature"] = signer.sign(_sth_signing_bytes(sth)).hex()
    return {
        "schema": ANCHOR_SCHEMA,
        "trade_id": trade_id,
        "exported_at": timestamp,
        "leaves": leaves,
        "merkle_root": root,
        "tree_size": tree_size,
        "sth": sth,
    }


def verify_anchor_file(data: Mapping[str, object]) -> dict[str, Any]:
    """Verify an anchor document **offline**; never raises.

    Nothing here touches a database, the filesystem or the network: the root is
    recomputed from ``leaves`` and the STH signature is checked against the
    ``did:key`` embedded in ``sth.signer_did``.

    Args:
        data: the decoded anchor document (a mapping).

    Returns:
        ``{"ok", "reason", "trade_id", "tree_size", "merkle_root",
        "signer_did"}``.  ``ok`` is ``True`` only when every check below
        passed; ``reason`` is ``"ok"`` then, and a machine-readable failure code
        (e.g. ``merkle_root_mismatch: ...``) otherwise.  The identifying fields
        echo what the *file claims*, so a failed report still says which file
        failed.
    """
    report: dict[str, Any] = {
        "ok": False,
        "reason": "",
        "trade_id": "",
        "tree_size": 0,
        "merkle_root": "",
        "signer_did": "",
    }
    try:
        _check_anchor(data, report)
    except AnchorVerificationError as exc:
        report["reason"] = str(exc)
        return report
    except Exception as exc:  # a verifier must never raise into a caller
        report["reason"] = f"unexpected_error:{type(exc).__name__}"
        return report
    report["ok"] = True
    report["reason"] = "ok"
    return report


def _check_anchor(data: Mapping[str, object], report: dict[str, Any]) -> None:
    """Run every check in contract order, filling ``report`` as it goes."""
    if not isinstance(data, Mapping):
        raise AnchorVerificationError("anchor_not_a_mapping")
    _echo_claims(data, report)

    # 1. schema
    if data.get("schema") != ANCHOR_SCHEMA:
        raise AnchorVerificationError(f"unsupported_schema:{data.get('schema')!r}")
    trade_id = data.get("trade_id")
    if not isinstance(trade_id, str) or not trade_id:
        raise AnchorVerificationError("trade_id_missing")

    # 2. recompute the commitments and the root from the leaves alone
    leaves = data.get("leaves")
    if not isinstance(leaves, list):
        raise AnchorVerificationError("leaves_not_a_list")
    if not leaves:
        raise AnchorVerificationError("leaves_empty")
    commitments = [_leaf_commitment(item, index) for index, item in enumerate(leaves)]
    log = MerkleLog()
    log.append_many(commitments)
    recomputed_root = log.root

    # 3. the recomputed root must match both the file and the signed head
    tree_size = data.get("tree_size")
    if isinstance(tree_size, bool) or not isinstance(tree_size, int):
        raise AnchorVerificationError("tree_size_not_an_int")
    if tree_size != len(leaves):
        raise AnchorVerificationError(
            f"tree_size_mismatch: tree_size={tree_size} leaves={len(leaves)}"
        )
    declared_root = data.get("merkle_root")
    if not isinstance(declared_root, str) or _HEX64.match(declared_root) is None:
        raise AnchorVerificationError("merkle_root_not_hex64")
    if declared_root != recomputed_root:
        raise AnchorVerificationError(
            f"merkle_root_mismatch: recomputed {recomputed_root} != file {declared_root}"
        )

    sth = data.get("sth")
    if not isinstance(sth, Mapping):
        raise AnchorVerificationError("sth_not_a_mapping")
    if sth.get("schema") != STH_SCHEMA:
        raise AnchorVerificationError(f"sth_schema_mismatch:{sth.get('schema')!r}")
    if sth.get("trade_id") != trade_id:
        raise AnchorVerificationError(
            f"trade_id_mismatch: file {trade_id!r} != sth {sth.get('trade_id')!r}"
        )
    sth_size = sth.get("tree_size")
    if isinstance(sth_size, bool) or not isinstance(sth_size, int):
        raise AnchorVerificationError("sth_tree_size_not_an_int")
    if sth_size != tree_size or sth_size != len(leaves):
        raise AnchorVerificationError(
            f"sth_tree_size_mismatch: sth={sth_size} file={tree_size} leaves={len(leaves)}"
        )
    sth_root = sth.get("merkle_root")
    if not isinstance(sth_root, str) or _HEX64.match(sth_root) is None:
        raise AnchorVerificationError("sth_merkle_root_not_hex64")
    if sth_root != recomputed_root:
        raise AnchorVerificationError(
            f"sth_merkle_root_mismatch: sth {sth_root} != recomputed {recomputed_root}"
        )
    timestamp = sth.get("timestamp")
    if not isinstance(timestamp, str) or not timestamp:
        raise AnchorVerificationError("sth_timestamp_missing")

    # 4. the STH signature, verified against the DID it names
    signer_did = sth.get("signer_did")
    if not isinstance(signer_did, str) or not signer_did:
        raise AnchorVerificationError("sth_signer_did_missing")
    signature_hex = sth.get("signature")
    if not isinstance(signature_hex, str) or _HEX128.match(signature_hex) is None:
        raise AnchorVerificationError("sth_signature_not_hex128")
    try:
        did = DID.parse(signer_did)
    except DIDError as exc:
        raise AnchorVerificationError(f"sth_signer_did_invalid:{exc}") from None
    if not did.is_key():
        raise AnchorVerificationError("sth_signer_did_not_a_did_key")
    if not did.verify(_sth_signing_bytes(sth), bytes.fromhex(signature_hex)):
        raise AnchorVerificationError("sth_signature_invalid")


def _echo_claims(data: Mapping[str, object], report: dict[str, Any]) -> None:
    """Best-effort copy of the file's claimed metadata into the report."""
    trade_id = data.get("trade_id")
    if isinstance(trade_id, str):
        report["trade_id"] = trade_id
    tree_size = data.get("tree_size")
    if isinstance(tree_size, int) and not isinstance(tree_size, bool):
        report["tree_size"] = tree_size
    merkle_root = data.get("merkle_root")
    if isinstance(merkle_root, str):
        report["merkle_root"] = merkle_root
    sth = data.get("sth")
    if isinstance(sth, Mapping):
        signer_did = sth.get("signer_did")
        if isinstance(signer_did, str):
            report["signer_did"] = signer_did


def _leaf_commitment(item: object, index: int) -> str:
    """Validate one ``leaves[i]`` entry and return its commitment string.

    ``seq`` is not covered by the root (only ``event_hash``/``state_hash`` are),
    but a well-formed anchor numbers its leaves ``1..n`` in stream order, so a
    malformed file is rejected instead of silently accepted.
    """
    if not isinstance(item, Mapping):
        raise AnchorVerificationError(f"leaf_{index}_not_a_mapping")
    seq = item.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq != index + 1:
        raise AnchorVerificationError(f"leaf_{index}_bad_seq:{seq!r}")
    event_hash = item.get("event_hash")
    if not isinstance(event_hash, str) or _HEX64.match(event_hash) is None:
        raise AnchorVerificationError(f"leaf_{index}_bad_event_hash")
    state_hash = item.get("state_hash")
    if not isinstance(state_hash, str) or _HEX64.match(state_hash) is None:
        raise AnchorVerificationError(f"leaf_{index}_bad_state_hash")
    return commitment(event_hash, state_hash)
