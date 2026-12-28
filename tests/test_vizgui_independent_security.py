"""Independent v0.6.1 adversarial regression checks for VizGui.

Place in tests/ and run: python -m pytest -q tests/test_vizgui_independent_security.py
Only temporary/mock state. No network listener, TV, real config or service access.

Expected behavior: tests should pass once failures are handled safely.
A test failing is evidence of a particular code path, not a complete exploit proof.

Tracked in the repository since 2026-12-11; every test passes on main. The
"expected fail" notes describe the reviewed versions, before the fixes.
"""
import copy
import io
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vizgui import config, devices, engine, securelink, webremote
from vizgui.attempts import AttemptLimiter
from engine_parts import patch_engine


@pytest.fixture
def isolated(monkeypatch):
    cfg = {"sources": [], "targets": [], "web": {
        "pin": "123456", "token": "shared-token", "devices": [],
        "admin_code": "1111-2222", "admin_token": "admin-secret",
    }}
    monkeypatch.setattr(config, "CFG", copy.deepcopy(cfg))
    # Capture a hypothetical durable config independently of the mutable CFG.
    disk = [copy.deepcopy(cfg)]

    def persist(data):
        disk[0] = copy.deepcopy(data)

    monkeypatch.setattr(config, "save_config", persist)
    patch_engine(monkeypatch, "save_config", persist)
    return disk


def _bare_engine():
    player = engine.Engine.__new__(engine.Engine)
    player._pair_attempts = AttemptLimiter()
    player._changed = Mock()
    return player


def test_phone_pairing_cannot_claim_one_time_pin_if_rotation_save_fails(isolated, monkeypatch):
    """EXPECTED FAIL on v0.6.1: token saved, later PIN save fails, API returns success.

    Persist first save normally, fail exactly the second save (PIN rotation).
    After a process restart, the durable config still contains the consumed PIN.
    """
    disk = isolated

    def failed_pin_save(_data):
        raise OSError("simulated disk full while persisting rotated PIN")

    # Adjusted after the fix (2026-12-11): pairing now writes the device and the
    # rotated PIN in ONE save (devices.issue -> config.save_config); the separate
    # engine.save_config PIN save this test originally failed no longer exists.
    # So the failure is injected at that single save. The original precondition
    # "len(devices) == 1" described the vulnerable state itself (device durable,
    # PIN not) and is now asserted impossible ("== []"), which is stricter.
    monkeypatch.setattr(config, "save_config", failed_pin_save)
    patch_engine(monkeypatch, "save_config", failed_pin_save)
    result = _bare_engine().web_pair("123456", "Test phone")
    assert disk[0]["web"]["pin"] == "123456"  # old PIN really remains on disk
    assert disk[0]["web"]["devices"] == []  # no device persisted without its PIN rotation
    assert "token" not in result  # no credential handed out
    assert config.CFG["web"]["pin"] != "123456"  # the exposed PIN is refused for this run
    assert result.get("ok") is not True, (
        "Pairing reported success although the one-time PIN rotation was not saved; "
        "the old PIN would return on restart"
    )


def test_normal_phone_pairing_rotates_pin_and_preserves_new_device(isolated):
    """Control test: don't repair the failure path by breaking legitimate pairing."""
    disk = isolated
    result = _bare_engine().web_pair("123456", "Test phone")
    assert result.get("ok") is True
    assert disk[0]["web"]["pin"] != "123456"
    assert disk[0]["web"]["devices"]
    assert devices.authorized(result["token"])


def test_full_pairing_reset_must_not_silently_fail_to_persist(isolated, monkeypatch):
    """EXPECTED FAIL on v0.6.1: reset changes live state but silently ignores disk errors.

    An old token may become authorized again after restart when no revocation
    was durably saved. Require explicit failure or fail-closed persistence.
    """
    disk = isolated
    old_shared_token = disk[0]["web"]["token"]

    def fail_save(_data):
        raise OSError("simulated disk full while saving revocation")

    patch_engine(monkeypatch, "save_config", fail_save)
    player = _bare_engine()
    # The function currently returns None even when saving fails.
    with pytest.raises(OSError):
        player.new_pairing()
    assert disk[0]["web"]["token"] == old_shared_token


def _request(server, path, payload, headers=None):
    body = json.dumps(payload).encode("utf-8")
    handler = webremote._WebHandler.__new__(webremote._WebHandler)
    handler.server = server
    handler.path = path
    handler.headers = {
        "Host": "127.0.0.1:8950", "Origin": "http://127.0.0.1:8950",
        "Content-Type": "application/json", "Content-Length": str(len(body)),
        **(headers or {}),
    }
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    status = []
    handler.send_response = lambda code: status.append(code)
    handler.send_header = lambda *a: None
    handler.end_headers = lambda: None
    handler.do_POST()
    raw = handler.wfile.getvalue()
    # Adjusted (2026-12-11): non-API 404s are plain text ("not found"), so only
    # decode JSON bodies. Status and the call assertions are unchanged.
    try:
        return status[0], json.loads(raw)
    except ValueError:
        return status[0], raw.decode("utf-8", "replace")


def test_admin_credentials_cannot_use_plaintext_listener(isolated):
    """Even a valid admin token should never authorize the plain HTTP port."""
    controller = SimpleNamespace(
        admin_request=Mock(return_value={"ok": True}),
        admin_authed=Mock(return_value=True),
    )
    server = SimpleNamespace(secure=False, win=controller)
    status, reply = _request(server, "/api/admin", {"action": "list"},
                             {"X-Viz-Admin": "admin-secret"})
    assert status == 403 and reply.get("ok") is False
    controller.admin_request.assert_not_called()


def test_spake_start_unavailable_on_plaintext_listener(isolated):
    """Do not provide pairing material through the unencrypted HTTP interface."""
    controller = SimpleNamespace(pairing_secret=Mock(return_value=None))
    server = SimpleNamespace(secure=False, win=controller)
    status, _ = _request(server, "/api/secure/pair", {"step": "start", "kind": "pin", "t": "2"})
    assert status == 404
    controller.pairing_secret.assert_not_called()


def test_spake_subgroup_and_role_separation():
    """A small sanity check, not a cryptographic proof or standards audit."""
    assert securelink.M not in (0, 1, securelink.N)
    assert securelink.N not in (0, 1)
    assert pow(securelink.M, securelink.Q, securelink.P) == 1
    assert pow(securelink.N, securelink.Q, securelink.P) == 1
    assert pow(securelink.G, securelink.Q, securelink.P) == 1
