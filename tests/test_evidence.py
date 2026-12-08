"""T-EVD: content-addressed evidence storage (CAS)."""

from __future__ import annotations

import json
import multiprocessing
import os
import tempfile
import tracemalloc
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_deal import (
    Evidence,
    EvidenceIntegrityError,
    EvidenceNotFound,
    EvidencePathError,
    EvidenceStore,
)
from agent_deal.clock import FakeClock
from agent_deal.hashing import sha256_hex

NOW = datetime(2026, 12, 7, 12, 0, 0, tzinfo=UTC)
_CHUNK = 8192


def _make(tmp_path: Path) -> tuple[EvidenceStore, FakeClock]:
    clock = FakeClock(NOW)
    return EvidenceStore(tmp_path / "evidence", clock=clock), clock


def _cas_files(store: EvidenceStore) -> list[Path]:
    cas = store.root / "cas"
    return [path for path in cas.rglob("*") if path.is_file()] if cas.exists() else []


def _can_symlink() -> bool:
    probe = Path(tempfile.mkdtemp())
    try:
        (probe / "target").write_text("x", encoding="utf-8")
        (probe / "link").symlink_to(probe / "target")
        return True
    except OSError:
        return False


_CAN_SYMLINK = _can_symlink()


# --- T-EVD-01 -------------------------------------------------------------


def test_put_is_idempotent_and_stores_one_copy(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    first = store.put(b"hello", "log")
    second = store.put(b"hello", "log")

    assert first == second
    assert first.sha256_hex == sha256_hex(b"hello")
    assert len(_cas_files(store)) == 1


def test_put_rejects_non_bytes() -> None:
    store, _ = _make(Path(tempfile.mkdtemp()))
    with pytest.raises(TypeError):
        store.put("not bytes", "log")  # type: ignore[arg-type]


# --- T-EVD-02 -------------------------------------------------------------


def test_put_file_streams_a_large_file_without_loading_it(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (10 * 1024 * 1024))

    tracemalloc.start()
    try:
        evidence = store.put_file(big, "bundle")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert evidence.size_bytes == 10 * 1024 * 1024
    assert evidence.sha256_hex == sha256_hex(b"x" * (10 * 1024 * 1024))
    # Streaming means O(chunk), not O(file).  Python's own buffered I/O adds a
    # fixed overhead (a few 8 KiB buffers plus file objects), so the bound is a
    # small multiple of the chunk -- ~20x under the file size and ~15x above the
    # observed ~35 KiB peak.  A whole-file read would be ~10 MiB.
    assert peak < 64 * _CHUNK, f"put_file peaked at {peak} bytes (not streaming)"


def test_put_file_missing_source_raises(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    with pytest.raises(EvidenceNotFound):
        store.put_file(tmp_path / "does-not-exist", "bundle")


# --- T-EVD-03 / 04 --------------------------------------------------------


def test_get_detects_tampered_bytes(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    evidence = store.put(b"original", "log")
    cas = store.root / "cas" / evidence.sha256_hex[:2] / evidence.sha256_hex
    cas.write_bytes(b"tampered")

    with pytest.raises(EvidenceIntegrityError):
        store.get(evidence)


def test_verify_passes_and_fails(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    evidence = store.put(b"data", "log")
    assert store.verify(evidence) is None

    cas = store.root / "cas" / evidence.sha256_hex[:2] / evidence.sha256_hex
    cas.write_bytes(b"corrupt")
    with pytest.raises(EvidenceIntegrityError):
        store.verify(evidence)


def test_get_missing_evidence_raises(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    missing = Evidence(sha256_hex="a" * 64, kind="log", size_bytes=0, created_at=NOW)
    with pytest.raises(EvidenceNotFound):
        store.get(missing)


# --- T-EVD-05 -------------------------------------------------------------


def test_path_traversal_is_rejected(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    malicious = Evidence(
        sha256_hex="../../etc/passwd", kind="log", size_bytes=0, created_at=NOW
    )
    with pytest.raises(EvidencePathError):
        store.get(malicious)


@pytest.mark.skipif(not _CAN_SYMLINK, reason="symlinks not permitted in this environment")
def test_a_symlinked_root_is_rejected(tmp_path: Path) -> None:
    external = tmp_path / "external"
    external.mkdir()
    link = tmp_path / "link"
    link.symlink_to(external, target_is_directory=True)
    with pytest.raises(EvidencePathError):
        EvidenceStore(link)


@pytest.mark.skipif(not _CAN_SYMLINK, reason="symlinks not permitted in this environment")
def test_a_symlinked_cas_directory_is_rejected(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    external = tmp_path / "outside"
    external.mkdir()
    cas = store.root / "cas"
    cas.mkdir()
    cas.rmdir()
    cas.symlink_to(external, target_is_directory=True)

    evidence = Evidence(sha256_hex="a" * 64, kind="log", size_bytes=0, created_at=NOW)
    with pytest.raises(EvidencePathError):
        store.get(evidence)


# --- T-EVD-06 -------------------------------------------------------------


def _put_worker(root: str, out_path: str) -> None:
    result: dict[str, str]
    try:
        store = EvidenceStore(root)
        result = {"sha256": store.put(b"same content", "log").sha256_hex}
    except BaseException as exc:  # pragma: no cover - surfaced as a test failure
        result = {"error": repr(exc)}
    Path(out_path).write_text(json.dumps(result), encoding="utf-8")


def test_concurrent_puts_produce_a_single_copy(tmp_path: Path) -> None:
    root = tmp_path / "cas_root"
    context = multiprocessing.get_context("spawn")
    outputs = [tmp_path / f"worker_{index}.json" for index in range(2)]
    processes = [
        context.Process(target=_put_worker, args=(str(root), str(out)), daemon=True)
        for out in outputs
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=90)
    for process in processes:
        assert process.exitcode == 0

    shas = {json.loads(out.read_text(encoding="utf-8"))["sha256"] for out in outputs}
    assert shas == {sha256_hex(b"same content")}

    cas = root / "cas"
    files = [path for path in cas.rglob("*") if path.is_file()]
    assert len(files) == 1


# --- additional model / store branches -----------------------------------


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"sha256_hex": "", "kind": "log", "size_bytes": 0, "created_at": NOW}, ValueError),
        ({"sha256_hex": "a" * 64, "kind": "", "size_bytes": 0, "created_at": NOW}, ValueError),
        ({"sha256_hex": "a" * 64, "kind": "log", "size_bytes": True, "created_at": NOW}, TypeError),
        ({"sha256_hex": "a" * 64, "kind": "log", "size_bytes": -1, "created_at": NOW}, ValueError),
        ({"sha256_hex": "a" * 64, "kind": "log", "size_bytes": 0, "created_at": "nope"}, TypeError),
        (
            {"sha256_hex": "a" * 64, "kind": "log", "size_bytes": 0,
             "created_at": datetime(2026, 1, 1)},
            ValueError,
        ),
    ],
)
def test_evidence_record_validation(kwargs: dict, error: type[Exception]) -> None:
    with pytest.raises(error):
        Evidence(**kwargs)  # type: ignore[arg-type]


def test_put_rejects_empty_kind(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    with pytest.raises(ValueError, match="kind"):
        store.put(b"x", "  ")


def test_put_accepts_bytearray(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    evidence = store.put(bytearray(b"bytes"), "log")
    assert evidence.sha256_hex == sha256_hex(b"bytes")
    assert store.get(evidence) == b"bytes"


def test_get_returns_the_original_bytes(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    evidence = store.put(b"payload", "log")
    assert store.get(evidence) == b"payload"


def test_verify_missing_evidence_raises(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    missing = Evidence(sha256_hex="b" * 64, kind="log", size_bytes=0, created_at=NOW)
    with pytest.raises(EvidenceNotFound):
        store.verify(missing)


def test_put_file_reuses_an_existing_digest(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    source = tmp_path / "f.bin"
    source.write_bytes(b"content")
    first = store.put_file(source, "bundle")
    second = store.put_file(source, "bundle")
    assert first == second
    assert len(_cas_files(store)) == 1


def test_symlinked_root_is_rejected_without_real_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "is_symlink", lambda self: True)
    with pytest.raises(EvidencePathError):
        EvidenceStore(tmp_path / "link")


def test_escape_check_rejects_a_path_outside_the_root(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    with pytest.raises(EvidencePathError):
        store._ensure_within_root(tmp_path / "elsewhere" / "x")


def test_path_normalization_strips_the_extended_length_prefix() -> None:
    from agent_deal.evidence.store import _normalized

    extended = Path("\\\\?\\C:\\Users\\x\\cas")
    assert _normalized(extended) == os.path.normcase("C:\\Users\\x\\cas")
    assert _normalized(Path("C:\\Users\\x\\cas")) == _normalized(extended)


# --- pre-check A: uri + media_type ---------------------------------------


def test_evidence_uri_is_derived_from_the_digest() -> None:
    sha = "a" * 64
    evidence = Evidence(sha256_hex=sha, kind="log", size_bytes=0, created_at=NOW)
    assert evidence.uri == f"cas://sha256/{sha[:2]}/{sha}"


def test_evidence_rejects_a_non_str_media_type() -> None:
    with pytest.raises(TypeError):
        Evidence(sha256_hex="a" * 64, kind="log", size_bytes=0, created_at=NOW, media_type=123)  # type: ignore[arg-type]


def test_verify_digest_resolves_and_reports_a_miss(tmp_path: Path) -> None:
    store, _ = _make(tmp_path)
    evidence = store.put(b"data", "log")
    assert store.verify_digest(evidence.sha256_hex) is None
    with pytest.raises(EvidenceNotFound):
        store.verify_digest("b" * 64)


def test_media_type_round_trips_through_the_index(tmp_path: Path) -> None:
    import sqlite3

    from agent_deal.store import SqliteStore

    db = tmp_path / "index.db"
    index = SqliteStore(db)
    store = EvidenceStore(tmp_path / "cas", index=index)

    none_ev = store.put(b"a", "log")
    empty_ev = store.put(b"b", "log", media_type="")
    typed_ev = store.put(b"c", "log", media_type="application/json")

    conn = sqlite3.connect(str(db))
    try:
        rows = {
            row[0]: row[1]
            for row in conn.execute("SELECT sha256, media_type FROM evidence_index")
        }
    finally:
        conn.close()
    index.close()

    assert rows[none_ev.sha256_hex] is None
    assert rows[empty_ev.sha256_hex] == ""
    assert rows[typed_ev.sha256_hex] == "application/json"
