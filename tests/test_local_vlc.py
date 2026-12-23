"""'VLC on this PC' for a desktop connected to a server on another computer:
the server's progress and next-episode commands, the loopback relay, the
local player and the target menu. Fakes and loopback only: no real VLC,
server or network."""
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from unittest import mock

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import engine as E
from vizgui.httpbase import QuickBindHTTPServer
from vizgui.streamrelay import StreamRelay


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    try:
        done(fn())
    except Exception as exc:                    # what run_async hands back
        done({"error": str(exc)})


# ── the server: progress and next episode ─────────────────────────────────

def test_progress_is_recorded_only_for_files_in_a_source(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    recorded = []
    monkeypatch.setattr(E.history, "record", lambda *a: recorded.append(a))
    monkeypatch.setattr(E, "web_path_ok", lambda p: p.startswith("/media/"))
    assert e.web_do("progress", {"path": "/media/a.mkv", "pos": 600, "dur": 1300,
                                 "title": "a.mkv"}) == {"ok": True}
    assert recorded == [("/media/a.mkv", 600, 1300, "a.mkv")]
    assert e.web_do("progress", {"path": "/etc/passwd", "pos": 1})["ok"] is False
    assert e.web_do("progress", {"path": "/media/a.mkv", "pos": "lots"})["ok"] is False
    assert len(recorded) == 1
    e.playback_role = "observer"
    assert e.web_do("progress", {"path": "/media/a.mkv", "pos": 1, "dur": 2})["ok"] is False


def test_neighbor_names_the_next_or_previous_episode(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    monkeypatch.setattr(E, "web_path_ok", lambda p: p.startswith("/media/"))
    monkeypatch.setattr(E.media, "next_file", lambda p: "/media/e02.mkv")
    monkeypatch.setattr(E.media, "prev_file", lambda p: None)
    assert e.web_do("neighbor", {"path": "/media/e01.mkv", "step": 1}) == {"ok": True, "path": "/media/e02.mkv"}
    assert e.web_do("neighbor", {"path": "/media/e01.mkv", "step": -1}) == {"ok": True, "path": ""}
    assert e.web_do("neighbor", {"path": "/elsewhere/e01.mkv"})["ok"] is False


def test_server_targets_say_their_type():
    e = E.Engine(run_async=E.run_sync)
    with mock.patch.object(E.config, "CFG", {"targets": [{"type": "cast", "name": "TV"},
                                                        {"type": "vlc", "name": "VLC (this PC)"}]}):
        assert [t["type"] for t in e.web_status()["targets"]] == ["cast", "vlc"]


# ── the relay ─────────────────────────────────────────────────────────────

DATA = bytes(range(256)) * 400


@pytest.fixture
def upstream():
    seen = []

    class Up(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_HEAD(self):
            self.do_GET(head=True)

        def do_GET(self, head=False):
            seen.append((self.command, self.path, self.headers.get("Range")))
            if self.path == "/media/gone":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            start, end, code = 0, len(DATA) - 1, 200
            if self.headers.get("Range"):
                a, b = self.headers["Range"].split("=")[1].split("-")
                start, end, code = int(a), int(b) if b else end, 206
            self.send_response(code)
            if code == 206:
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(DATA)}")
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.send_header("Set-Cookie", "must-not-pass=1")
            self.end_headers()
            if not head:
                self.wfile.write(DATA[start:end + 1])
    httpd = QuickBindHTTPServer(("127.0.0.1", 0), Up)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    relay = StreamRelay(lambda req, timeout: urllib.request.urlopen(req, timeout=timeout),
                        lambda p: base + p)
    yield relay, seen
    relay.stop()
    httpd.shutdown()
    httpd.server_close()


def test_relay_passes_streams_and_seeking_through(upstream):
    relay, seen = upstream
    url = relay.add("/media/T")
    assert url.startswith("http://127.0.0.1:")
    with urllib.request.urlopen(url, timeout=5) as r:
        assert r.read() == DATA and r.headers["Content-Type"] == "video/mp4"
        assert r.headers.get("Set-Cookie") is None          # only what VLC needs
    req = urllib.request.Request(url, headers={"Range": "bytes=100-199"})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 206 and r.read() == DATA[100:200]
        assert r.headers["Content-Range"] == f"bytes 100-199/{len(DATA)}"
    with urllib.request.urlopen(urllib.request.Request(url, method="HEAD"), timeout=5) as r:
        assert r.headers["Content-Length"] == str(len(DATA))
    assert ("GET", "/media/T", "bytes=100-199") in seen


def test_relay_serves_only_its_links_to_this_computer(upstream):
    import http.client
    relay, seen = upstream
    url = relay.add("/media/T")
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(url.rsplit("/", 1)[0] + "/guessed", timeout=5)
    assert err.value.code == 404
    conn = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
    conn.request("GET", "/" + url.rsplit("/", 1)[1], headers={"Host": "rebound.example"})
    assert conn.getresponse().status == 403                 # DNS rebinding
    assert relay._httpd.server_address[0] == "127.0.0.1"
    gone = relay.add("/media/gone")
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(gone, timeout=5)
    assert err.value.code == 404                            # the server's answer passes on


def test_relay_reports_a_server_that_went_away():
    def unreachable(req, timeout):
        raise urllib.error.URLError("no route")
    relay = StreamRelay(unreachable, lambda p: "https://192.0.2.1:8951" + p)
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(relay.add("/media/T"), timeout=5)
        assert err.value.code == 502
    finally:
        relay.stop()


# ── the local player ──────────────────────────────────────────────────────

class FakeVlc:
    def __init__(self):
        self.started, self.calls = [], []
        self.state = {"idle": True, "busy": False}

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.started.append((path, resume))
        return "playing"

    def status(self):
        return dict(self.state)

    def pause(self):
        self.calls.append("pause")

    def pause_only(self):
        self.calls.append("pause_only")

    def stop(self):
        self.calls.append("stop")

    def seek(self, secs):
        self.calls.append(("seek", secs))

    def seek_to(self, secs):
        self.calls.append(("seek_to", secs))

    def volume(self, action):
        self.calls.append(("volume", action))


class FakeRelay:
    def add(self, server_path):
        return "http://127.0.0.1:5555/x" + server_path.rsplit("/", 1)[-1]

    def stop(self):
        self.stopped = True


class FakeClient:
    local = False

    def __init__(self):
        self.commands = []
        self.next_path = "/media/e02.mkv"

    def request_media(self, path, player="vlc"):
        return {"ok": True, "url": "/media/TICKET"} if path.startswith("/media/") else {"ok": False, "error": "File is not available"}

    def command(self, kind, **payload):
        self.commands.append((kind, payload))
        if kind == "neighbor":
            return {"ok": True, "path": self.next_path}
        return {"ok": True}


def player():
    from vizgui.qmlbridge.localplay import LocalPlayer
    now = [1000.0]
    client, vlc = FakeClient(), FakeVlc()
    p = LocalPlayer(client, run=sync, vlc=vlc, relay=FakeRelay(), clock=lambda: now[0])
    return p, client, vlc, now


def test_plays_a_server_file_through_the_relay_and_reports_progress():
    p, client, vlc, now = player()
    p.play("/media/e01.mkv", 120)
    assert vlc.started == [("http://127.0.0.1:5555/xTICKET", 120)]
    assert p.request["state"] == "starting"
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 130, "dur": 1300}
    p.poll()
    assert p.now["title"] == "e01.mkv" and p.now["state"] == "PLAYING" and p.request is None
    assert ("progress", {"path": "/media/e01.mkv", "pos": 130, "dur": 1300, "title": "e01.mkv",
                         "playing": True}) in client.commands
    reports = len(client.commands)
    now[0] += 5
    p.poll()
    assert len(client.commands) == reports                  # not every poll
    now[0] += 20
    vlc.state["pos"] = 160
    p.poll()
    assert client.commands[-1][1]["pos"] == 160
    vlc.state["state"] = "PAUSED"
    p.poll()                                                # paused: the exact place, at once
    assert client.commands[-1][1]["pos"] == 160


def test_a_finished_episode_is_recorded_and_the_next_one_plays():
    p, client, vlc, now = player()
    p.auto_next = True
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 1295, "dur": 1300}
    p.poll()
    vlc.state = {"idle": True, "busy": False}
    p.poll()
    assert ("progress", {"path": "/media/e01.mkv", "pos": 1300, "dur": 1300, "title": "e01.mkv",
                         "playing": False}) in client.commands
    assert ("neighbor", {"path": "/media/e01.mkv", "step": 1}) in client.commands
    assert p.path == "/media/e02.mkv" and len(vlc.started) == 2


def test_stopped_early_keeps_the_place_and_doesnt_skip_ahead():
    p, client, vlc, _ = player()
    p.auto_next = True
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 400, "dur": 1300}
    p.poll()
    vlc.state = {"idle": True, "busy": False}
    p.poll()
    assert client.commands[-1] == ("progress", {"path": "/media/e01.mkv", "pos": 400, "dur": 1300,
                                                "title": "e01.mkv", "playing": False})
    assert not any(k == "neighbor" for k, _ in client.commands)


def test_waits_while_vlc_is_still_opening_the_stream():
    p, client, vlc, _ = player()
    p.play("/media/e01.mkv")
    p.poll()                                                # idle: not started yet
    assert p._timer.isActive() and not any(k == "progress" for k, _ in client.commands)


def test_controls_and_a_refused_file():
    p, client, vlc, _ = player()
    p.play("/media/e01.mkv")
    for action in ("playpause", "rewind", "forward"):
        p.transport(action)
    p.seek_to(300)
    assert p.key("volup") and not p.key("power")             # TV keys aren't VLC's
    assert vlc.calls == ["pause", ("seek", -30), ("seek", 30), ("seek_to", 300), ("volume", "up")]
    p.transport("next")
    assert p.path == "/media/e02.mkv"
    p.play("/elsewhere/x.mkv")
    assert p.request["state"] == "failed" and "not available" in p.request["error"]


# ── the target menu ───────────────────────────────────────────────────────

class Controller(QObject):
    status_changed = Signal(dict)
    connection_changed = Signal(bool)
    error = Signal(str)
    server_restarted = Signal()

    def __init__(self, client):
        super().__init__()
        self.client = client
        self.sent = []

    def command(self, kind, **payload):
        self.sent.append((kind, payload))


SERVER = {"ok": True, "server": {"name": "cachyos"}, "target_index": 0, "auto_next": True,
          "targets": [{"name": "Den TV (Cast)", "type": "cast", "selectable": True},
                      {"name": "VLC (this PC)", "type": "vlc", "selectable": True}],
          "now": {"title": "on-the-tv.mkv", "state": "PLAYING", "pos": 5, "dur": 100}}


def backend(remote=True, with_local=True):
    from vizgui.qmlbridge.backend import RemoteBackend
    from vizgui.qmlbridge.localplay import LocalPlayer
    client = FakeClient()
    client.local = not remote
    local = LocalPlayer(client, run=sync, vlc=FakeVlc(), relay=FakeRelay()) if with_local else None
    controller = Controller(client)
    b = RemoteBackend(controller, local=local)
    controller.status_changed.emit(dict(SERVER))
    return b, controller, local


def test_remote_server_lists_vlc_here_and_names_its_own_vlc():
    b, _, _ = backend()
    assert [t["name"] for t in b.status["targets"]] == ["Den TV (Cast)", "VLC on cachyos", "VLC on this PC"]
    assert b.status["now"]["title"] == "on-the-tv.mkv"      # still the server's until picked


def test_same_computer_server_lists_nothing_extra():
    b, _, _ = backend(remote=False, with_local=False)
    assert [t["name"] for t in b.status["targets"]] == ["Den TV (Cast)", "VLC (this PC)"]
    from vizgui.qmlbridge import localplay
    same = FakeClient()
    same.local = True
    assert localplay.offered(same) is False


def test_vlc_here_is_offered_only_where_vlc_is_installed(monkeypatch):
    from vizgui.qmlbridge import localplay
    client = FakeClient()
    monkeypatch.setattr(localplay.platforms, "has_vlc", lambda: False)
    assert localplay.offered(client) is False
    monkeypatch.setattr(localplay.platforms, "has_vlc", lambda: True)
    assert localplay.offered(client) is True and localplay.offered(None) is False


def test_picking_vlc_here_plays_here_and_the_rest_still_reaches_the_server():
    b, controller, local = backend()
    b.command("target", index=2)
    assert controller.sent == [] and b.status["target_index"] == 2
    b.command("cast", path="/media/e01.mkv", resume=60)
    assert local.path == "/media/e01.mkv" and local._vlc.started[-1][1] == 60
    assert b.status["playback_request"]["state"] == "starting"     # until VLC plays it
    local._vlc.state = {"idle": False, "state": "PLAYING", "pos": 61, "dur": 1300}
    local.poll()
    assert b.status["now"]["title"] == "e01.mkv" and not b.status["playback_request"]
    b.command("transport", action="playpause")
    b.command("key", cmd="volup")
    b.command("key", cmd="power")                           # the TV remote: the server's
    b.command("audio", i=1)                                 # VLC's own menus
    assert controller.sent == [("key", {"cmd": "power"})]
    assert local.auto_next is True                          # the server's setting
    b.command("target", index=0)                            # back to the TV
    assert controller.sent[-1] == ("target", {"index": 0})
    b.command("cast", path="/media/e02.mkv", resume=0)
    assert controller.sent[-1] == ("cast", {"path": "/media/e02.mkv", "resume": 0})


# ── a desktop playing from the server counts as playing ───────────────────

def test_server_status_shows_a_desktop_playing_from_it(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    monkeypatch.setattr(E.history, "record", lambda *a: None)
    monkeypatch.setattr(E, "web_path_ok", lambda p: p.startswith("/media/"))
    clock = [100.0]
    monkeypatch.setattr(E.time, "monotonic", lambda: clock[0])
    report = {"path": "/media/e04.mkv", "pos": 900, "dur": 3000, "title": "e04.mkv"}
    e.web_do("progress", dict(report, playing=True))
    assert e.remote_playing() == {"title": "e04.mkv", "pos": 900, "dur": 3000}
    with mock.patch.object(E.config, "CFG", {"targets": []}):
        assert e.web_status()["remote_playing"]["title"] == "e04.mkv"
    clock[0] += 61                                          # stopped reporting: not playing
    assert e.remote_playing() is None
    e.web_do("progress", dict(report, playing=True))
    e.web_do("progress", dict(report, playing=False))       # paused, stopped or finished
    assert e.remote_playing() is None


def test_an_update_doesnt_restart_a_server_a_desktop_is_playing_from(monkeypatch):
    from vizgui import service, updates
    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"active": "active"})
    restarted = []
    monkeypatch.setattr(service, "control", lambda action: restarted.append(action) or (True, ""))

    class Client:
        def __init__(self, timeout=None):
            pass

        def connection_status(self):
            return answer
    import vizgui.server_client as sc
    monkeypatch.setattr(sc, "ServerClient", Client)
    answer = {"ok": True, "now": {"state": ""}, "remote_playing": {"title": "e04.mkv", "pos": 1, "dur": 2}}
    assert "A computer is playing" in updates.restart_server_if_idle() and restarted == []
    answer = {"ok": True, "now": {"state": ""}, "remote_playing": None}
    assert updates.restart_server_if_idle() == "" and restarted == ["restart"]


def test_display_backend_is_a_linux_choice(monkeypatch):
    from vizgui import appearance
    assert appearance.backend_choice_applies("linux") and appearance.backend_choice_applies("freebsd14")
    assert not appearance.backend_choice_applies("win32")
    assert not appearance.backend_choice_applies("darwin")
    # A "xcb" saved on Windows (e.g. copied settings) must not reach Qt there.
    monkeypatch.setattr(appearance, "load", lambda: ("system", "xcb"))
    monkeypatch.setattr(appearance, "backend_choice_applies", lambda platform=None: False)
    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    appearance.apply_startup()
    import os
    assert "QT_QPA_PLATFORM" not in os.environ
    from vizgui.qmlbridge import settings_rows
    assert settings_rows._linux_backend() is False


# ── switching away from VLC pauses it ─────────────────────────────────────

def test_picking_another_target_pauses_vlc_on_this_pc():
    b, controller, local = backend()
    b.command("target", index=2)
    b.command("cast", path="/media/e04.mkv", resume=0)
    local._vlc.state = {"idle": False, "state": "PLAYING", "pos": 820, "dur": 3466}
    local.poll()
    b.command("target", index=0)                            # the TV
    assert "pause_only" in local._vlc.calls
    assert local._client.commands[-1] == ("progress", {"path": "/media/e04.mkv", "pos": 820,
                                                       "dur": 3466, "title": "e04.mkv", "playing": False})


def test_picking_another_target_pauses_the_servers_vlc(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    vlc = FakeVlc()
    e.targets = {"vlc": vlc, "cast": FakeVlc()}
    targets = [{"type": "vlc", "name": "VLC (this PC)"}, {"type": "cast", "name": "TV", "addr": "192.0.2.21"}]
    remembered = []
    monkeypatch.setattr(e, "remember", lambda: remembered.append(True))
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    with mock.patch.object(E.config, "CFG", {"targets": targets}):
        e.target_index, e.target, e.active = 0, "vlc", vlc
        e._np_state = "PLAYING"
        e.set_target_index(1)
        assert vlc.calls == ["pause_only"] and remembered == [True]
        e.target_index, e.target, e.active = 0, "vlc", vlc
        e._np_state = "PAUSED"                              # already paused: left alone
        vlc.calls.clear()
        e.set_target_index(1)
        assert vlc.calls == []


def test_a_refused_tv_key_is_logged_once_not_every_poll(caplog):
    import logging
    e = E.Engine(run_async=E.run_sync)
    with caplog.at_level(logging.INFO):
        for _ in range(10):
            e._tv_done({"error": "HTTP Error 403: Forbidden", "reason": "auth"})
    assert caplog.text.count("SmartCast status") == 1
