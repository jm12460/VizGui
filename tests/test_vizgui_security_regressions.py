"""Security regression tests for VizGui's current main branch.

Copy into <repo>/tests/test_security_regressions.py and run, from the checkout:
    python -m pytest -q tests/test_security_regressions.py

These tests are fully isolated: no real sockets, server processes, or receivers.
Two tests are EXPECTED TO FAIL against the reviewed 2026-12-10 main checkout,
because they assert desired secure behavior not yet present.

Tracked in the repository since 2026-12-11; every test passes on main. The
"expected fail" notes describe the reviewed versions, before the fixes.
"""

import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

from vizgui import config, devices, engine, securelink, webremote
from vizgui.attempts import AttemptLimiter
from engine_parts import patch_engine


def _mock_secure_post(server, payload):
    """Invoke the real HTTP handler without creating a TCP listener."""
    body = json.dumps(payload).encode("utf-8")
    handler = webremote._WebHandler.__new__(webremote._WebHandler)
    handler.server = server
    handler.path = "/api/secure/pair"
    handler.headers = {
        "Host": "127.0.0.1:8951",
        "Origin": "https://127.0.0.1:8951",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
    }
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    status = []
    handler.send_response = lambda n: status.append(n)
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None
    handler.do_POST()
    assert status, "HTTP handler sent no response"
    return status[0], json.loads(handler.wfile.getvalue())


def test_completed_pin_pairing_rejected_after_pin_rotation(monkeypatch):
    """A prior PIN must not authorize a NEW device token after PIN reset.

    EXPECTED FAIL: PendingExchanges retains the pre-rotation token issuer,
    and the finish endpoint does not check a credential generation.
    """
    monkeypatch.setattr(config, "CFG", {
        "sources": [], "targets": [],
        "web": {"pin": "123456", "token": "old-token", "devices": []},
    })
    monkeypatch.setattr(config, "save_config", lambda data: None)
    limiter = AttemptLimiter()

    def pairing_secret(kind):
        if kind != "pin":
            return None
        return (config.CFG["web"]["pin"],
                lambda name: devices.issue(name, "desktop"), limiter)

    server = SimpleNamespace(
        secure=True, fingerprint="aa" * 32,
        exchanges=securelink.PendingExchanges(),
        win=SimpleNamespace(pairing_secret=pairing_secret),
    )
    client = securelink.ClientExchange("pin", "123456", server.fingerprint)
    start_status, started = _mock_secure_post(
        server, {"step": "start", **client.start()}
    )
    assert start_status == 200 and started.get("ok") is True
    confirm = client.finish(started)
    assert isinstance(confirm, str) and confirm

    # Simulate the user's New PIN & QR action while a pairing is pending.
    config.CFG["web"]["pin"] = "654321"
    config.CFG["web"]["token"] = "new-token"
    devices.forget_all(config.CFG)
    limiter.reset()

    _, finished = _mock_secure_post(server, {
        "step": "finish", "id": started["id"], "confirm": confirm,
        "name": "Previously pending desktop",
    })
    assert finished.get("ok") is not True, (
        "A device was authorized using an exchange started before PIN rotation"
    )
    assert not config.CFG["web"].get("devices"), (
        "PIN reset must not create an unexpectedly paired device"
    )


def test_playback_command_cannot_persist_arbitrary_cast_endpoint(monkeypatch):
    """Playback-only credentials should not edit the persistent target list.

    EXPECTED FAIL: web_do('addcast') currently accepts a caller-supplied address
    and port and persists it without requiring administrative authorization.
    If target addition is intentionally granted to all paired phones, replace
    this policy assertion with a documented trust-boundary decision and tests
    limiting addition to recently discovered addresses.
    """
    monkeypatch.setattr(config, "CFG", {"targets": []})
    patch_engine(monkeypatch, "save_config", lambda data: None)
    playback = engine.Engine.__new__(engine.Engine)
    playback.playback_role = "owner"
    playback.target_index = 0
    playback.set_target_index = Mock()
    playback._status = Mock()
    playback._changed = Mock()

    playback.web_do("addcast", {
        "addr": "192.0.2.123", "name": "Unverified endpoint",
        "cast_port": "12345",
    })
    assert config.CFG["targets"] == [], (
        "Playback command persisted an arbitrary client-supplied endpoint"
    )


def test_private_admin_endpoint_rejects_plain_http():
    """A baseline check: remote administration must require encrypted port."""
    fake_admin = SimpleNamespace(
        admin_request=Mock(return_value={"ok": True}),
        admin_authed=Mock(return_value=True),
    )
    server = SimpleNamespace(secure=False, win=fake_admin)
    body = json.dumps({"action": "list"}).encode()
    handler = webremote._WebHandler.__new__(webremote._WebHandler)
    handler.server = server
    handler.path = "/api/admin"
    handler.headers = {
        "Host": "127.0.0.1:8950",
        "Origin": "http://127.0.0.1:8950",
        "Content-Type": "application/json",
        "Content-Length": str(len(body)),
        "X-Viz-Admin": "fake-admin-token",
    }
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    statuses = []
    handler.send_response = lambda code: statuses.append(code)
    handler.send_header = lambda *args: None
    handler.end_headers = lambda: None
    handler.do_POST()
    assert statuses == [403]
    fake_admin.admin_request.assert_not_called()


def test_pending_exchange_cannot_be_replayed():
    pending = securelink.PendingExchanges()
    ident = pending.add("pin", "confirmation", "opaque")
    assert pending.take(ident) == ("pin", "confirmation", "opaque")
    assert pending.take(ident) is None
