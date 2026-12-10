"""Rotating the phone PIN or the admin code revokes encrypted pairings still in
progress, and a paired phone can only add Cast devices the server found itself.
Isolated: the real HTTP handler runs on in-memory streams, no sockets."""
import io
import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vizgui import chromecast, config, devices, engine, securelink, webremote
from vizgui.attempts import AttemptLimiter

FP = "aa" * 32


def _post(server, payload):
    body = json.dumps(payload).encode()
    handler = webremote._WebHandler.__new__(webremote._WebHandler)
    handler.server = server
    handler.path = "/api/secure/pair"
    handler.headers = {"Host": "127.0.0.1:8951", "Origin": "https://127.0.0.1:8951",
                       "Content-Type": "application/json", "Content-Length": str(len(body))}
    handler.rfile = io.BytesIO(body)
    handler.wfile = io.BytesIO()
    handler.send_response = lambda n: None
    handler.send_header = lambda *a: None
    handler.end_headers = lambda: None
    handler.do_POST()
    return json.loads(handler.wfile.getvalue())


@pytest.fixture
def cfg(monkeypatch):
    monkeypatch.setattr(config, "CFG", {
        "sources": [], "targets": [],
        "web": {"pin": "123456", "token": "old-token", "devices": [],
                "admin_code": "1111-2222", "admin_token": "admin-old"}})
    monkeypatch.setattr(config, "save_config", lambda data: None)
    return config.CFG


def _server(issue=None):
    limiter = AttemptLimiter()

    def pairing_secret(kind):
        web = config.CFG["web"]
        if kind == "pin":
            return web["pin"], issue or (lambda name: devices.issue(name, "desktop")), limiter
        if kind == "admin":
            return web["admin_code"], web["admin_token"], limiter
        return None

    return SimpleNamespace(secure=True, fingerprint=FP,
                           exchanges=securelink.PendingExchanges(),
                           win=SimpleNamespace(pairing_secret=pairing_secret))


def _start(server, kind, code):
    client = securelink.ClientExchange(kind, code, FP)
    started = _post(server, {"step": "start", **client.start()})
    assert started.get("ok") is True
    return started["id"], client.finish(started)


def _finish(server, ident, confirm):
    return _post(server, {"step": "finish", "id": ident, "confirm": confirm, "name": "Desk"})


def test_pin_pairing_still_works(cfg):
    server = _server()
    result = _finish(server, *_start(server, "pin", "123456"))
    assert result["ok"] is True and devices.authorized(result["secret"])


def test_new_pin_refuses_a_pairing_started_with_the_old_one(cfg):
    server = _server()
    pending = _start(server, "pin", "123456")
    eng = engine.Engine.__new__(engine.Engine)
    eng._pair_attempts = AttemptLimiter()
    eng.new_pairing()
    result = _finish(server, *pending)
    assert result["ok"] is False and "changed" in result["error"]
    assert config.CFG["web"]["devices"] == []


def test_pin_changed_and_changed_back_still_refuses(cfg):
    """ABA: the same PIN value again is a new credential."""
    server = _server()
    pending = _start(server, "pin", "123456")
    devices.forget_all(config.CFG)
    config.CFG["web"]["pin"] = "654321"
    devices.forget_all(config.CFG)
    config.CFG["web"]["pin"] = "123456"
    assert _finish(server, *pending)["ok"] is False
    assert config.CFG["web"]["devices"] == []


def test_rotation_during_completion_takes_the_new_device_back_out(cfg):
    """New PIN & QR lands while the device token is being issued."""
    def issue_then_rotate(name):
        token = devices.issue(name, "desktop")
        devices.forget_all(config.CFG)          # the rotation wins the race...
        config.CFG["web"]["devices"].append(    # ...but issue's save came later
            {"id": "x", "name": name, "kind": "desktop", "hash": devices._hash(token)})
        return token

    server = _server(issue_then_rotate)
    result = _finish(server, *_start(server, "pin", "123456"))
    assert result["ok"] is False
    assert config.CFG["web"]["devices"] == []


def test_concurrent_rotation_and_completion_never_leave_a_stale_device(cfg):
    """Many finishes racing a rotation: each one either completes before the
    rotation (and is then removed by it) or is refused."""
    servers = [_server() for _ in range(8)]    # one attempt limiter each
    pending = [(srv, _start(srv, "pin", "123456")) for srv in servers]
    go = threading.Event()
    results = []

    def finish(p):
        go.wait()
        srv, started = p
        results.append(_finish(srv, *started))

    def rotate():
        go.wait()
        devices.revoke("pin")
        config.CFG["web"]["pin"] = "999999"
        devices.forget_all(config.CFG)

    threads = [threading.Thread(target=finish, args=(p,)) for p in pending]
    threads.append(threading.Thread(target=rotate))
    for t in threads:
        t.start()
    go.set()
    for t in threads:
        t.join(5)
    assert len(results) == 8
    assert config.CFG["web"]["devices"] == []
    assert not any(devices.authorized(r.get("secret")) for r in results if r.get("ok"))


def test_new_admin_code_refuses_a_pairing_started_with_the_old_one(cfg):
    from vizgui import server_identity, source_admin
    server = _server()
    pending = _start(server, "admin", "1111-2222")
    identity = server_identity.server_info()
    result = source_admin.SourceManager().handle(
        {"action": "admin_code_new", "server_id": identity["id"],
         "instance_id": identity["instance_id"]}, local=True)
    assert result["ok"] is True and config.CFG["web"]["admin_code"] != "1111-2222"
    assert _finish(server, *pending)["ok"] is False


def test_admin_token_replaced_without_a_revoke_is_still_refused(cfg):
    server = _server()
    pending = _start(server, "admin", "1111-2222")
    config.CFG["web"]["admin_token"] = "admin-new"
    assert _finish(server, *pending)["ok"] is False


def test_admin_pairing_still_works(cfg):
    server = _server()
    result = _finish(server, *_start(server, "admin", "1111-2222"))
    assert result == {"ok": True, "secret": "admin-old"}


# ---- adding Cast targets from the phone ----

@pytest.fixture
def owner(monkeypatch):
    monkeypatch.setattr(config, "CFG", {"targets": []})
    monkeypatch.setattr(engine, "save_config", lambda data: None)
    monkeypatch.setattr(chromecast, "_discovered", {})
    eng = engine.Engine.__new__(engine.Engine)
    eng.playback_role = "owner"
    eng.set_target_index = Mock()
    eng._status = Mock()
    eng._changed = Mock()
    return eng


def test_phone_cannot_add_an_address_no_scan_found(owner):
    result = owner.web_do("addcast", {"addr": "192.0.2.123", "cast_port": "12345"})
    assert result["ok"] is False and config.CFG["targets"] == []


def test_phone_adds_a_scanned_tv_with_the_scanned_port_and_id(owner):
    chromecast.remember_discovered([{"name": "Den TV", "addr": "10.0.0.5",
                                     "cast_port": "8009", "uuid": "u-1"}])
    owner.web_do("addcast", {"addr": "10.0.0.5", "name": "<b>x</b>", "cast_port": "22",
                             "uuid": "spoof"})
    assert config.CFG["targets"] == [{"type": "cast", "name": "Den TV", "addr": "10.0.0.5",
                                      "cast_port": "8009", "uuid": "u-1"}]
    owner.set_target_index.assert_called_once_with(0)


def test_scan_results_expire(owner):
    clock = [100.0]
    chromecast.remember_discovered([{"name": "TV", "addr": "10.0.0.6", "cast_port": "8009",
                                     "uuid": ""}], clock=lambda: clock[0])
    assert chromecast.discovered("10.0.0.6", clock=lambda: clock[0]) is not None
    clock[0] += chromecast.DISCOVERY_TTL + 1
    assert chromecast.discovered("10.0.0.6", clock=lambda: clock[0]) is None


def test_scanning_remembers_what_it_found(monkeypatch):
    monkeypatch.setattr(chromecast, "_discovered", {})
    out = 'device="Chromecast" device_name="Den TV" address="10.0.0.5:8009" uuid="u-1"\n'
    monkeypatch.setattr(chromecast.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(stdout=out))
    chromecast.scan_cast_devices()
    assert chromecast.discovered("10.0.0.5")["name"] == "Den TV"
