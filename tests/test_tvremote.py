"""TV remote backends against fake TVs speaking each protocol over real
(loopback) websockets. No real TV is contacted."""
import base64
import json
import sys
import threading
import types
import urllib.parse

import pytest

from fake_ws_server import FakeServer
from vizgui import config, tvremote
from vizgui.tvremote import lg, samsung, wol
from vizgui.tvremote.ws import WebSocket, WebSocketError


def _to(server):
    """A connect function that sends every TV URL to the fake server."""
    def connect(url, timeout=10):
        parts = urllib.parse.urlsplit(url)
        path = parts.path + ("?" + parts.query if parts.query else "")
        return WebSocket(f"ws://127.0.0.1:{server.port}{path}", timeout=timeout)
    return connect


# ── websocket client ──────────────────────────────────────────────────────

def test_websocket_messages_pings_and_fragments():
    got = []

    def handler(peer):
        peer.send(b"hi", opcode=0x9)                      # ping first
        peer.send("hel", fin=False)
        peer.send(b"lo", opcode=0x0)                      # continuation
        got.append(peer.recv())
        peer.send("x" * 70000)                            # 64-bit length
        peer.recv()
    server = FakeServer(handler)
    try:
        with WebSocket(f"ws://127.0.0.1:{server.port}/a?b=1") as sock:
            assert sock.recv(timeout=3) == "hello"
            sock.send("from client")
            assert len(sock.recv(timeout=3)) == 70000
        assert got == ["from client"] and server.paths == ["/a?b=1"]
    finally:
        server.close()


def test_websocket_refused_handshake():
    import socket
    listener = socket.socket(); listener.bind(("127.0.0.1", 0)); listener.listen()

    def refuse():
        conn, _ = listener.accept()
        conn.recv(4096)
        conn.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
        conn.close()
    threading.Thread(target=refuse, daemon=True).start()
    with pytest.raises(WebSocketError):
        WebSocket(f"ws://127.0.0.1:{listener.getsockname()[1]}/", timeout=3)
    listener.close()


# ── Samsung ───────────────────────────────────────────────────────────────

def _samsung_tv(allow=True, keys=None):
    def handler(peer):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(peer.path).query)
        assert base64.b64decode(query["name"][0]) == b"VizGui"
        peer.send(json.dumps({"event": "ms.remote.touchEnable"}))   # ignored at startup
        if not allow:
            peer.send(json.dumps({"event": "ms.channel.unauthorized"}))
            return
        peer.send(json.dumps({"event": "ms.channel.connect", "data": {"token": "tok123"}}))
        while True:
            keys.append(json.loads(peer.recv()))
    return handler


def test_samsung_pair_and_keys(monkeypatch):
    keys = []
    server = FakeServer(_samsung_tv(keys=keys))
    monkeypatch.setattr(wol, "mac_for", lambda host: "aa:bb:cc:dd:ee:ff")
    try:
        fields = samsung.pair("tv.lan", connect=_to(server))
        assert fields == {"tv_brand": "samsung", "tv_host": "tv.lan", "tv_token": "tok123",
                          "tv_mac": "aa:bb:cc:dd:ee:ff"}
        remote = samsung.SamsungRemote(fields, connect=_to(server))
        remote.send("volup")
        remote.send("ok")
        import time
        deadline = time.time() + 3
        while len(keys) < 2 and time.time() < deadline:
            time.sleep(0.02)
        assert [k["params"]["DataOfCmd"] for k in keys] == ["KEY_VOLUP", "KEY_ENTER"]
        assert keys[0]["method"] == "ms.remote.control"
        assert "token=tok123" in server.paths[-1]
        remote.close()
    finally:
        server.close()


def test_samsung_refused_needs_pairing():
    server = FakeServer(_samsung_tv(allow=False))
    try:
        with pytest.raises(tvremote.PairingNeeded):
            samsung.pair("tv.lan", connect=_to(server))
    finally:
        server.close()


def test_samsung_power_wakes_a_sleeping_tv(monkeypatch):
    woke = []
    monkeypatch.setattr(wol, "wake", lambda mac: woke.append(mac) or True)

    def unreachable(url, timeout=10):
        raise ConnectionRefusedError("off")
    remote = samsung.SamsungRemote({"tv_host": "tv.lan", "tv_mac": "aa:bb:cc:dd:ee:ff"},
                                   connect=unreachable)
    remote.send("power")
    assert woke == ["aa:bb:cc:dd:ee:ff"]
    with pytest.raises(tvremote.Unreachable):
        remote.send("volup")


# ── LG ────────────────────────────────────────────────────────────────────

def _lg_tv(buttons, requests, known_key="lgkey", reject_signed=False):
    state = {}

    def handler(peer):
        if peer.path.startswith("/input"):
            while True:
                buttons.append(peer.recv())
        message = json.loads(peer.recv())
        assert message["type"] == "register"
        signed = "signatures" in message["payload"]["manifest"]
        if reject_signed and signed:
            peer.send(json.dumps({"type": "error", "id": "register_0", "error": "bad sig"}))
            message = json.loads(peer.recv())
        key = message["payload"].get("client-key")
        if key != known_key:
            peer.send(json.dumps({"type": "response", "id": "register_0",
                                  "payload": {"pairingType": "PROMPT"}}))
            if key:
                return
        peer.send(json.dumps({"type": "registered", "id": "register_0",
                              "payload": {"client-key": known_key}}))
        while True:
            request = json.loads(peer.recv())
            requests.append(request["uri"])
            payload = ({"socketPath": f"ws://127.0.0.1:{state['port']}/input/1"}
                       if request["uri"].endswith("getPointerInputSocket") else {})
            peer.send(json.dumps({"type": "response", "id": request["id"], "payload": payload}))
    return handler, state


@pytest.mark.parametrize("reject_signed", [False, True])
def test_lg_pair_and_buttons(monkeypatch, reject_signed):
    buttons, requests = [], []
    handler, state = _lg_tv(buttons, requests, reject_signed=reject_signed)
    server = FakeServer(handler)
    state["port"] = server.port
    monkeypatch.setattr(wol, "mac_for", lambda host: None)
    try:
        fields = lg.pair("tv.lan", connect=_to(server))
        assert fields == {"tv_brand": "lg", "tv_host": "tv.lan", "tv_key": "lgkey", "tv_mac": ""}
        remote = lg.LgRemote(fields, connect=_to(server))
        remote.send("up")
        remote.send("power")
        import time
        deadline = time.time() + 3
        while not buttons and time.time() < deadline:
            time.sleep(0.02)
        assert buttons == ["type:button\nname:UP\n\n"]
        assert requests == ["ssap://com.webos.service.networkinput/getPointerInputSocket",
                            "ssap://system/turnOff"]
        remote.close()
    finally:
        server.close()


def test_lg_forgotten_key_needs_pairing():
    handler, state = _lg_tv([], [], known_key="new")
    server = FakeServer(handler)
    try:
        remote = lg.LgRemote({"tv_host": "tv.lan", "tv_key": "old"}, connect=_to(server))
        with pytest.raises(tvremote.PairingNeeded):
            remote.send("ok")
    finally:
        server.close()


# ── Google TV / Android TV (library faked) ────────────────────────────────

@pytest.fixture
def fake_atv(monkeypatch, tmp_path):
    lib = types.ModuleType("androidtvremote2")

    class CannotConnect(Exception): pass
    class ConnectionClosed(Exception): pass
    class InvalidAuth(Exception): pass

    class AndroidTVRemote:
        instances = []

        def __init__(self, name, certfile, keyfile, host):
            self.name, self.certfile, self.keyfile, self.host = name, certfile, keyfile, host
            self.keys = []
            AndroidTVRemote.instances.append(self)

        async def async_generate_cert_if_missing(self):
            open(self.certfile, "w").write("CERT")
            open(self.keyfile, "w").write("KEY")

        async def async_start_pairing(self):
            if self.host == "nowhere":
                raise CannotConnect()

        async def async_finish_pairing(self, code):
            if code != "ABC123":
                raise InvalidAuth()

        async def async_connect(self):
            if open(self.certfile).read() != "CERT":
                raise InvalidAuth()

        def keep_reconnecting(self):
            pass

        def send_key_command(self, key):
            self.keys.append(key)

        def disconnect(self):
            pass

    lib.AndroidTVRemote = AndroidTVRemote
    lib.CannotConnect, lib.ConnectionClosed, lib.InvalidAuth = (
        CannotConnect, ConnectionClosed, InvalidAuth)
    monkeypatch.setitem(sys.modules, "androidtvremote2", lib)
    return lib


def test_androidtv_pairing_and_keys(fake_atv):
    from vizgui.tvremote import androidtv
    assert androidtv.available()
    session = androidtv.PairingSession("10.0.0.7")
    session.start()
    with pytest.raises(tvremote.PairingNeeded):
        session.finish("WRONG1")
    fields = session.finish("ABC123")
    assert fields["tv_brand"] == "androidtv" and fields["tv_host"] == "10.0.0.7"
    assert base64.b64decode(fields["tv_cert"]) == b"CERT"
    remote = androidtv.AndroidTvRemote(fields)
    remote.send("ok")
    remote.send("mute")
    used = fake_atv.AndroidTVRemote.instances[-1]
    assert used.keys == ["KEYCODE_DPAD_CENTER", "KEYCODE_VOLUME_MUTE"]
    import os, stat
    assert stat.S_IMODE(os.stat(used.keyfile).st_mode) == 0o600
    assert used.keyfile.startswith(config.CONFIG_DIR)


def test_androidtv_unreachable_and_missing_library(fake_atv, monkeypatch):
    from vizgui.tvremote import androidtv
    with pytest.raises(tvremote.Unreachable):
        androidtv.PairingSession("nowhere").start()
    monkeypatch.setitem(sys.modules, "androidtvremote2", None)
    assert not androidtv.available()
    with pytest.raises(tvremote.MissingLibrary):
        androidtv.AndroidTvRemote({"tv_cert": "x", "tv_certkey": "y"}).send("ok")


# ── registry, Wake-on-LAN ─────────────────────────────────────────────────

def test_registry_caches_and_forgets(monkeypatch):
    target = {"type": "cast", "addr": "10.0.0.5", "tv_brand": "samsung", "tv_host": "10.0.0.9",
              "tv_token": "t"}
    first = tvremote.for_target(target)
    assert isinstance(first, samsung.SamsungRemote) and tvremote.for_target(dict(target)) is first
    assert tvremote.paired_label(target) == "Samsung"
    assert tvremote.for_target({"type": "cast", "tv_brand": "nope"}) is None
    clean = tvremote.without_tv({**target, "smartcast_host": "h", "auth_token": "a"})
    assert clean == {"type": "cast", "addr": "10.0.0.5"}
    # A second TV gets its own connection; pairing one again replaces only its own.
    other = tvremote.for_target({**target, "addr": "10.0.0.6", "tv_host": "10.0.0.10"})
    closed = []
    first.close, other.close = lambda: closed.append("first"), lambda: closed.append("other")
    assert tvremote.for_target(target) is first and not closed
    assert tvremote.for_target({**target, "tv_token": "new"}) is not first and closed == ["first"]
    assert tvremote.paired_label({"smartcast_host": "h", "auth_token": "a"}) == "Vizio SmartCast"


def test_wake_on_lan_packet_and_mac_lookup(monkeypatch, tmp_path):
    sent = []

    class Sock:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def setsockopt(self, *a): pass
        def sendto(self, data, addr): sent.append((data, addr))
    monkeypatch.setattr(wol.socket, "socket", Sock)
    assert wol.wake("AA-BB-CC-DD-EE-FF")
    data = sent[0][0]
    assert data[:6] == b"\xff" * 6 and data[6:12] == bytes.fromhex("aabbccddeeff") and len(data) == 102
    assert not wol.wake("not a mac")

    import subprocess
    def run(cmd, **kw):
        out = "10.0.0.9 dev wlan0 lladdr 11:22:33:44:55:66 REACHABLE\n" if cmd[0] == "ip" else ""
        return subprocess.CompletedProcess(cmd, 0, out, "")
    none = str(tmp_path / "no-arp")
    assert wol.mac_for("10.0.0.9", run=run, arp_file=none) == "11:22:33:44:55:66"
    assert wol.mac_for("10.0.0.10", run=run, arp_file=none) is None
    # /proc/net/arp first, so it works without `ip` (Flatpak sandbox).
    arp = tmp_path / "arp"
    arp.write_text("IP address       HW type     Flags       HW address            Mask     Device\n"
                   "10.0.0.7         0x1         0x2         aa:bb:cc:00:11:22     *        eth0\n"
                   "10.0.0.8         0x1         0x0         00:00:00:00:00:00     *        eth0\n")
    never = lambda *a, **k: (_ for _ in ()).throw(OSError("no ip here"))
    assert wol.mac_for("10.0.0.7", run=never, arp_file=str(arp)) == "aa:bb:cc:00:11:22"
    assert wol.mac_for("10.0.0.8", run=never, arp_file=str(arp)) is None


def test_websocket_over_tls_with_a_self_signed_tv_certificate(tmp_path):
    import ssl
    from vizgui import securelink
    cert, key = securelink.ensure_certificate(str(tmp_path))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)

    def handler(peer):
        peer.send("secure " + peer.recv())
    server = FakeServer(handler, tls=ctx)
    try:
        with WebSocket(f"wss://127.0.0.1:{server.port}/x", timeout=3) as sock:
            sock.send("hello")
            assert sock.recv(timeout=3) == "secure hello"
    finally:
        server.close()


def test_engine_sends_keys_to_a_paired_samsung(monkeypatch):
    from test_engine import make_engine
    e, _, statuses = make_engine()
    sent = []

    class Remote:
        label = "Samsung TV"

        def send(self, cmd):
            if cmd == "home":
                raise tvremote.Unreachable("Can't reach the Samsung TV at 10.0.0.9")
            sent.append(cmd)

        def status_text(self):
            return "Samsung TV remote"
    monkeypatch.setattr(tvremote, "for_target", lambda target: Remote())
    assert e.has_tv_keys() and not e.volume_via_target()   # TV volume, not Cast's
    e.send_key("volup")
    e.send_key("power")
    assert sent == ["volup", "power"]
    e.send_key("home")
    assert "Can't reach the Samsung TV" in statuses[-1]
    e.poll_tv()
    status = e.web_status()
    assert status["tv_keys"] is True and status["tv"] == "Samsung TV remote"


def test_setup_pairs_and_removes_a_tv_remote(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import dialogs
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(config, "CFG", {"web": {"token": "t", "pin": "1", "port": 8950},
                                        "sources": [], "targets": [
                                            {"type": "cast", "name": "Den", "addr": "10.0.0.5",
                                             "smartcast_host": "10.0.0.5:7345",
                                             "auth_token": "old"}]})
    monkeypatch.setattr(dialogs, "run_async", lambda fn, done: done(fn()))
    choices = iter(["Samsung", "Remove the paired TV remote"])
    seen = {}

    def pick(parent, title, label, items, accepted):
        seen["items"] = items
        accepted(next(choices))
    monkeypatch.setattr(dialogs, "item_input", pick)
    monkeypatch.setattr(dialogs, "text_input",
                        lambda parent, title, label, accepted, text="": accepted("10.0.0.9"))
    monkeypatch.setattr(dialogs, "confirm", lambda parent, title, text, yes: yes())
    monkeypatch.setattr(samsung, "pair", lambda host: {"tv_brand": "samsung", "tv_host": host,
                                                       "tv_token": "tok", "tv_mac": ""})
    dialog = dialogs.SetupDialog(None)
    dialog.tgt_list.setCurrentRow(0)
    dialog._pair()
    target = dialog.targets[0]
    assert target["tv_brand"] == "samsung" and target["tv_host"] == "10.0.0.9"
    assert "auth_token" not in target and "smartcast_host" not in target   # replaced Vizio
    assert "[TV remote: Samsung]" in dialog.tgt_list.item(0).text()
    assert config.CFG["targets"][0].get("auth_token") == "old"           # not saved yet
    dialog.tgt_list.setCurrentRow(0)
    dialog._pair()
    assert "Remove the paired TV remote" in seen["items"]
    assert tvremote.paired_label(dialog.targets[0]) == ""
    assert dialog.targets[0] == {"type": "cast", "name": "Den", "addr": "10.0.0.5"}
