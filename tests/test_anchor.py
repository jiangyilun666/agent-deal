"""Anchor files (contract section B): export, offline verify, and the CLI.

Two layers are covered:

* the library -- :func:`agent_deal.anchor.export_anchor` /
  :func:`agent_deal.anchor.verify_anchor_file` over a real (factory-built) event
  stream, including every way a file can be tampered with;
* the CLI -- ``anchor export`` / ``anchor verify`` driven through ``main``, where
  a real ``TradeEngine`` writes the events being anchored.

The expensive fixtures (the demo keyring, the anchor itself, the populated
database) are module-scoped: the pure-Python Ed25519 key derivation costs ~1.6s
per call, so deriving it once per test would dominate the run.
"""

from __future__ import annotations

import copy
import gc
import io
import json
import shutil
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any

import pytest

from agent_deal.anchor import (
    ANCHOR_SCHEMA,
    STH_SCHEMA,
    export_anchor,
    verify_anchor_file,
)
from agent_deal.cli.main import main
from agent_deal.demo_keys import ARBITER_DID, BUYER_DID, demo_signers
from agent_deal.events.envelope import TradeEvent
from agent_deal.machine.replay import replay_snapshots
from agent_deal.merkle import MerkleLog
from agent_deal.models import format_event_time
from agent_deal.net import NodeIdentity
from tests.cli_helpers import CLI_NOW, base_argv, deliver_cmd, propose_cmd
from tests.factories import build_stream, happy_path_steps

TRADE_ID = "trd_1"

#: Frozen export timestamp; the STH carries strings only (no floats).
TIMESTAMP = format_event_time(CLI_NOW)


# -- fixtures -------------------------------------------------------------


@pytest.fixture(scope="module")
def signers() -> dict[str, NodeIdentity]:
    """The demo keyring, derived once for the whole module."""
    return demo_signers()


@pytest.fixture(scope="module")
def signer(signers: dict[str, NodeIdentity]) -> NodeIdentity:
    """The default anchoring identity (the arbiter)."""
    return signers[ARBITER_DID]


@pytest.fixture(scope="module")
def anchor(signer: NodeIdentity) -> dict[str, Any]:
    """One exported anchor, handed out as a deep copy to each tampering test."""
    events = _events()
    return export_anchor(
        events[0].trade_id, events, signer=signer, timestamp=TIMESTAMP
    )


@pytest.fixture
def document(anchor: dict[str, Any]) -> dict[str, Any]:
    """A mutable copy: a tampering test must never poison the shared anchor."""
    return copy.deepcopy(anchor)


@pytest.fixture(scope="module")
def trade_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A real database holding propose -> fund -> deliver, built once."""
    db = tmp_path_factory.mktemp("anchor-db") / "t.db"
    _make_trade(db)
    return db


# -- helpers --------------------------------------------------------------


def _events() -> list[TradeEvent]:
    """A real propose -> ... -> settle stream, hash-linked by the factories."""
    return build_stream(happy_path_steps())


def _flip(digest: str) -> str:
    """Return a *different* digest of the same length that is still lowercase hex."""
    return ("0" if digest[0] != "0" else "1") + digest[1:]


def _write(path: Path, document: dict[str, Any]) -> None:
    path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _make_trade(db: Path) -> None:
    """Drive propose -> fund -> deliver through the CLI (a real event stream)."""
    out = io.StringIO()
    with redirect_stdout(out):  # setup chatter, not under test
        assert main(base_argv(db, *propose_cmd())) == 0
        assert main(base_argv(db, "fund", "--trade-id", TRADE_ID, "--command-id", "c2")) == 0
        assert main(base_argv(db, *deliver_cmd())) == 0


def _copy_database(source: Path, target: Path) -> Path:
    """Copy a SQLite database (WAL mode) including its sidecar files."""
    for suffix in ("", "-wal", "-shm"):
        sidecar = source.with_name(source.name + suffix)
        if sidecar.exists():
            shutil.copyfile(sidecar, target.with_name(target.name + suffix))
    return target


def _delete_database(path: Path) -> None:
    """Remove a SQLite database (WAL mode) and its sidecars.

    ``main`` never closes the store, and on Windows a connection that is only
    kept alive by a reference cycle still locks the file, so collect first.
    """
    gc.collect()
    for suffix in ("", "-wal", "-shm"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists():
            sidecar.unlink()


def _export(db: Path, target: Path, *extra: str) -> int:
    return main(base_argv(db, "anchor", "export", "--trade-id", TRADE_ID,
                          "--output", str(target), *extra))


# -- library: export ------------------------------------------------------


def test_timestamp_is_the_documented_format() -> None:
    assert TIMESTAMP == "2024-01-01T00:00:00.000000Z"


def test_export_then_verify_returns_ok(anchor: dict[str, Any]) -> None:
    events = _events()

    assert set(anchor) == {
        "schema",
        "trade_id",
        "exported_at",
        "leaves",
        "merkle_root",
        "tree_size",
        "sth",
    }
    assert anchor["schema"] == ANCHOR_SCHEMA
    assert anchor["trade_id"] == events[0].trade_id
    assert anchor["exported_at"] == TIMESTAMP
    assert anchor["tree_size"] == len(events)
    assert len(anchor["leaves"]) == len(events)
    for leaf in anchor["leaves"]:
        assert set(leaf) == {"seq", "event_hash", "state_hash"}
        assert len(leaf["event_hash"]) == 64
        assert len(leaf["state_hash"]) == 64

    # The leaves are exactly (event hash, post-event state hash), in stream order.
    views = replay_snapshots(events)
    assert [leaf["seq"] for leaf in anchor["leaves"]] == [event.seq for event in events]
    assert [leaf["event_hash"] for leaf in anchor["leaves"]] == [event.hash for event in events]
    assert [leaf["state_hash"] for leaf in anchor["leaves"]] == [view.state_hash for view in views]

    # The root is the Merkle root of `f"{event_hash}:{state_hash}"` commitments.
    log = MerkleLog()
    log.append_many(
        [f"{event.hash}:{view.state_hash}" for event, view in zip(events, views, strict=True)]
    )
    assert anchor["merkle_root"] == log.root

    sth = anchor["sth"]
    assert set(sth) == {
        "schema",
        "trade_id",
        "tree_size",
        "merkle_root",
        "timestamp",
        "signer_did",
        "signature",
    }
    assert sth["schema"] == STH_SCHEMA
    assert sth["trade_id"] == anchor["trade_id"]
    assert sth["tree_size"] == anchor["tree_size"]
    assert sth["merkle_root"] == anchor["merkle_root"]
    assert sth["timestamp"] == TIMESTAMP
    assert sth["signer_did"] == ARBITER_DID
    assert len(sth["signature"]) == 128

    report = verify_anchor_file(anchor)
    assert report["ok"] is True
    assert report["reason"] == "ok"
    assert report["trade_id"] == anchor["trade_id"]
    assert report["tree_size"] == anchor["tree_size"]
    assert report["merkle_root"] == anchor["merkle_root"]
    assert report["signer_did"] == ARBITER_DID


def test_verify_accepts_a_json_round_trip(anchor: dict[str, Any], tmp_path: Path) -> None:
    path = tmp_path / "anchor.json"
    _write(path, anchor)

    report = verify_anchor_file(json.loads(path.read_text(encoding="utf-8")))

    assert report["ok"] is True


# -- library: tampering ---------------------------------------------------


@pytest.mark.parametrize("index", [0, 2, 5])
def test_tampered_state_hash_fails_on_root_mismatch(
    document: dict[str, Any], index: int
) -> None:
    leaf = document["leaves"][index]
    leaf["state_hash"] = _flip(leaf["state_hash"])

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "merkle_root_mismatch" in report["reason"]


def test_tampered_event_hash_fails_on_root_mismatch(document: dict[str, Any]) -> None:
    document["leaves"][1]["event_hash"] = _flip(document["leaves"][1]["event_hash"])

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "merkle_root_mismatch" in report["reason"]


def test_dropped_leaf_fails(document: dict[str, Any]) -> None:
    document["leaves"].pop()
    document["tree_size"] -= 1
    document["sth"]["tree_size"] -= 1

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "merkle_root_mismatch" in report["reason"]


def test_tampered_signature_fails(document: dict[str, Any]) -> None:
    document["sth"]["signature"] = _flip(document["sth"]["signature"])

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert report["reason"] == "sth_signature_invalid"


def test_signature_is_bound_to_the_named_did(
    signers: dict[str, NodeIdentity], anchor: dict[str, Any]
) -> None:
    events = _events()
    buyer_signed = export_anchor(
        events[0].trade_id, events, signer=signers[BUYER_DID], timestamp=TIMESTAMP
    )
    assert verify_anchor_file(buyer_signed)["ok"] is True

    # Claim the arbiter signed it: the signature no longer matches the named DID.
    buyer_signed["sth"]["signer_did"] = ARBITER_DID
    report = verify_anchor_file(buyer_signed)

    assert report["ok"] is False
    assert report["reason"] == "sth_signature_invalid"
    assert anchor["sth"]["signer_did"] == ARBITER_DID


def test_tampered_sth_merkle_root_fails(document: dict[str, Any]) -> None:
    document["sth"]["merkle_root"] = _flip(document["sth"]["merkle_root"])

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "sth_merkle_root_mismatch" in report["reason"]


@pytest.mark.parametrize("delta", [-1, 1])
def test_tampered_tree_size_fails(document: dict[str, Any], delta: int) -> None:
    document["tree_size"] += delta

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "tree_size_mismatch" in report["reason"]


def test_tampered_sth_tree_size_fails(document: dict[str, Any]) -> None:
    document["sth"]["tree_size"] += 1

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "sth_tree_size_mismatch" in report["reason"]


def test_unknown_schema_fails(document: dict[str, Any]) -> None:
    document["schema"] = "agent-deal/anchor/v0"

    report = verify_anchor_file(document)

    assert report["ok"] is False
    assert "unsupported_schema" in report["reason"]


@pytest.mark.parametrize(
    "broken",
    [
        {},
        {"schema": ANCHOR_SCHEMA},
        {"schema": ANCHOR_SCHEMA, "trade_id": "trd_1", "leaves": []},
        {
            "schema": ANCHOR_SCHEMA,
            "trade_id": "trd_1",
            "leaves": [{"seq": 1, "event_hash": "nope", "state_hash": "nope"}],
            "merkle_root": "0" * 64,
            "tree_size": 1,
        },
    ],
)
def test_verify_never_raises_on_garbage(broken: dict[str, Any]) -> None:
    report = verify_anchor_file(broken)

    assert report["ok"] is False
    assert report["reason"]  # always a concrete reason


# -- CLI: round trip ------------------------------------------------------


def test_cli_export_then_verify_round_trip(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "anchor.json"

    assert _export(trade_db, target) == 0
    exported = json.loads(capsys.readouterr().out)
    assert exported["ok"] is True
    assert exported["command"] == "anchor export"
    data = exported["data"]
    assert data["trade_id"] == TRADE_ID
    assert data["tree_size"] == 3  # propose + fund + deliver
    assert data["signer_did"] == ARBITER_DID
    assert data["output"] == str(target)

    # The artefact itself: documented schema, sorted keys, trailing newline.
    text = target.read_text(encoding="utf-8")
    assert text.endswith("\n") and not text.endswith("\n\n")
    document = json.loads(text)
    assert document["schema"] == ANCHOR_SCHEMA
    assert document["merkle_root"] == data["merkle_root"]
    assert document["tree_size"] == 3

    # Deterministic bytes: anchoring the same trade again is byte-identical.
    second = tmp_path / "anchor-again.json"
    assert _export(trade_db, second) == 0
    capsys.readouterr()
    assert second.read_bytes() == target.read_bytes()

    assert main(base_argv(trade_db, "anchor", "verify", "--file", str(target))) == 0
    verified = json.loads(capsys.readouterr().out)
    assert verified["ok"] is True
    assert verified["command"] == "anchor verify"
    assert verified["data"]["trade_id"] == TRADE_ID
    assert verified["data"]["tree_size"] == 3
    assert verified["data"]["merkle_root"] == data["merkle_root"]
    assert verified["data"]["signer_did"] == ARBITER_DID


def test_cli_verify_tampered_file_exits_3(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "anchor.json"
    assert _export(trade_db, target) == 0
    capsys.readouterr()

    document = json.loads(target.read_text(encoding="utf-8"))
    document["leaves"][0]["state_hash"] = _flip(document["leaves"][0]["state_hash"])
    _write(target, document)

    assert main(base_argv(trade_db, "anchor", "verify", "--file", str(target))) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["type"] == "AnchorVerificationError"
    assert "merkle_root_mismatch" in payload["error"]["message"]


def test_cli_verify_human_output_says_failed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "anchor.json"
    _write(target, {"schema": "agent-deal/anchor/v0"})

    assert main(["anchor", "verify", "--file", str(target)]) == 3
    assert "FAILED" in capsys.readouterr().err


# -- CLI: offline verification -------------------------------------------


def test_cli_verify_does_not_need_a_db(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "anchor.json"
    assert _export(trade_db, target) == 0
    capsys.readouterr()

    # No --db and no --clock at all: the file is the only input.
    assert main(["--json", "anchor", "verify", "--file", str(target)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["data"]["trade_id"] == TRADE_ID

    assert main(["anchor", "verify", "--file", str(target)]) == 0
    assert capsys.readouterr().out.startswith("OK:")


def test_cli_verify_works_after_the_database_is_gone(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A private copy, because this test deletes the database on purpose.
    db = _copy_database(trade_db, tmp_path / "t.db")
    target = tmp_path / "anchor.json"
    assert _export(db, target) == 0
    capsys.readouterr()

    _delete_database(db)
    assert not db.exists()
    assert main(["--json", "anchor", "verify", "--file", str(target)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True

    # ... and the library agrees, with no store object in sight.
    assert verify_anchor_file(json.loads(target.read_text(encoding="utf-8")))["ok"] is True


def test_cli_verify_missing_file_exits_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--json", "anchor", "verify", "--file", str(tmp_path / "nope.json")]) == 3
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["type"] == "AnchorVerificationError"


# -- CLI: export guards ---------------------------------------------------


def test_cli_export_honours_signer_did(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "anchor.json"
    assert _export(trade_db, target, "--signer-did", BUYER_DID) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["signer_did"] == BUYER_DID

    document = json.loads(target.read_text(encoding="utf-8"))
    assert document["sth"]["signer_did"] == BUYER_DID
    assert verify_anchor_file(document)["ok"] is True


def test_cli_export_rejects_an_unknown_signer(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "a.json"

    assert _export(trade_db, target, "--signer-did", "did:web:example.com") == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["error"]["type"] == "CommandRejectedError"
    assert not target.exists()


def test_cli_export_rejects_an_unknown_trade(
    trade_db: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "a.json"

    assert main(base_argv(trade_db, "anchor", "export", "--trade-id", "trd_missing",
                          "--output", str(target))) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "CommandRejectedError"
    assert not target.exists()
