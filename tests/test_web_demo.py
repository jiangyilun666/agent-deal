"""T-WEB: the live web demo, driven over real HTTP.

Two paths are exercised end to end, exactly as a human would click them:

* **settled**  — the delivery passes contract -> supply -> sandbox -> deal, and
  the 12,000 USD escrow is released to the seller;
* **refunded** — the seller ships code that disagrees with its manifest, supply
  rejects it, and the money goes back to the buyer.

The server is the real ``web_demo/server.py`` bound to an ephemeral port, so
these tests fail if the demo (or the four-package wiring) breaks.

Skipped when the sibling packages are not importable (e.g. a bare CI checkout).
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SERVER_PATH = ROOT / "web_demo" / "server.py"

START_WALLET = {"buyer": 100_000, "escrow": 0, "seller": 0}
SETTLED_WALLET = {"buyer": 88_000, "escrow": 0, "seller": 12_000}


def _load_server_module():
    """Import ``web_demo/server.py`` by path (it is not a package)."""
    spec = importlib.util.spec_from_file_location("web_demo_server_under_test", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """Boot the real server, with its workspace temp dirs kept out of the repo.

    ``tempfile.gettempdir()`` falls back to the CWD when ``TMPDIR`` is an MSYS
    path, which would litter the checkout; point the server at pytest's tmpdir.
    """
    workspace = tmp_path_factory.mktemp("ats-web")
    saved = {key: os.environ.get(key) for key in ("TMPDIR", "TEMP", "TMP")}
    for key in saved:
        os.environ[key] = str(workspace)
    tempfile.tempdir = None
    module = _load_server_module()
    if not module.COMPONENTS_AVAILABLE:
        pytest.skip(f"ATS components not importable: {module.COMPONENTS_ERROR}")

    server = module.DemoServer(("127.0.0.1", 0), module.DemoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[0], server.server_address[1]
    base = f"http://{host}:{port}"
    try:
        yield module, base
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        tempfile.tempdir = None


def _request(base: str, path: str, *, data: bytes | None = None, timeout: float = 60.0):
    request = urllib.request.Request(
        base + path,
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), exc.headers.get("Content-Type", "") if exc.headers else ""


def _run_cycle(base: str, *, malicious: bool) -> list[dict[str, Any]]:
    """POST a run, then drain the SSE stream until ``done``/``fatal``."""
    status, body, _ = _request(
        base, "/api/run", data=json.dumps({"malicious": malicious}).encode()
    )
    assert status == 202, body
    started = json.loads(body)
    assert started["run_id"]
    assert started["stream"].startswith("/api/stream?run_id=")

    events: list[dict[str, Any]] = []
    with urllib.request.urlopen(base + started["stream"], timeout=60) as stream:
        for line in stream:
            text = line.decode().strip()
            if not text.startswith("data:"):
                continue
            event = json.loads(text[len("data:"):].strip())
            events.append(event)
            if event.get("kind") in ("done", "fatal"):
                break
    return events


def _kinds(events: list[dict[str, Any]]) -> list[str]:
    return [event.get("kind") for event in events]


def _modules(events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {
        event["module"]: event
        for event in events
        if event.get("kind") == "module" and "module" in event
    }


# --- static surface -------------------------------------------------------


def test_index_is_served(demo) -> None:
    _module, base = demo
    status, body, content_type = _request(base, "/")
    assert status == 200
    assert "text/html" in content_type
    page = body.decode("utf-8")
    assert "ATS · Live Trust Cycle" in page
    assert "Start Trust Cycle" in page


def test_health_reports_all_components(demo) -> None:
    _module, base = demo
    status, body, content_type = _request(base, "/api/health")
    assert status == 200
    assert "application/json" in content_type
    payload = json.loads(body)
    assert payload["ok"] is True
    assert payload["components_available"] is True
    assert payload["components_error"] is None


def test_unknown_endpoint_is_404(demo) -> None:
    _module, base = demo
    status, _body, _content_type = _request(base, "/api/nope")
    assert status == 404


def test_stream_without_run_id_is_400(demo) -> None:
    _module, base = demo
    status, _body, _content_type = _request(base, "/api/stream", timeout=10)
    assert status == 400


def test_unknown_run_id_is_404(demo) -> None:
    _module, base = demo
    status, _body, _content_type = _request(base, "/api/stream?run_id=nope", timeout=10)
    assert status == 404


def test_bad_json_body_is_400(demo) -> None:
    _module, base = demo
    status, _body, _content_type = _request(base, "/api/run", data=b"not-json")
    assert status == 400


# --- the two real cycles --------------------------------------------------


def test_settled_cycle_releases_the_escrow(demo) -> None:
    _module, base = demo
    events = _run_cycle(base, malicious=False)

    assert "fatal" not in _kinds(events)
    modules = _modules(events)
    for name in ("contract", "supply", "sandbox", "deal"):
        assert name in modules, f"module {name!r} never reported: {_kinds(events)}"
        assert modules[name]["status"] == "done", modules[name]

    deal = modules["deal"]
    assert deal["data"]["state"] == "SETTLED"

    money = [event for event in events if event.get("kind") == "money"]
    assert money, "no money event was emitted"
    assert money[-1]["wallet"] == SETTLED_WALLET

    done = events[-1]
    assert done["kind"] == "done"
    assert done["status"] == "settled"
    assert done["wallet"] == SETTLED_WALLET
    assert done["trade_id"].startswith("trd_web_")


def test_refunded_cycle_returns_the_money(demo) -> None:
    _module, base = demo
    events = _run_cycle(base, malicious=True)

    assert "fatal" not in _kinds(events)
    modules = _modules(events)
    supply = modules.get("supply")
    assert supply is not None, f"supply never reported: {_kinds(events)}"
    assert supply["status"] == "error"
    assert "ast-shell-execution" in supply["message"] or "shell" in supply["message"].lower()

    money = [event for event in events if event.get("kind") == "money"]
    assert money
    assert money[-1]["wallet"] == START_WALLET

    done = events[-1]
    assert done["kind"] == "done"
    assert done["status"] == "refunded"
    assert done["wallet"] == START_WALLET


def test_settled_run_records_a_signed_event_chain(demo) -> None:
    """The demo is only honest if the underlying trade really went through the engine."""
    _module, base = demo
    events = _run_cycle(base, malicious=False)
    deal = _modules(events)["deal"]
    data = deal["data"]
    assert data["events"] >= 5
    assert len(data["state_hash"]) == 64
