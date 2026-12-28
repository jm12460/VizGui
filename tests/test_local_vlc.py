"""'VLC on this PC' for a desktop connected to a server on another computer:
the server's progress and next-episode commands, the loopback relay, the
local player and the target menu. Fakes and loopback only: no real VLC,
server or network."""
import os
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
from engine_parts import patch_engine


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
    monkeypatch.setattr(E.history, "record", lambda *a, who: recorded.append(a))
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith("/media/"))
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
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith("/media/"))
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
        self.commands, self.raw = [], []          # commands: without who sent it
        self.next_path = "/media/e02.mkv"

    def request_media(self, path, player="vlc"):
        return {"ok": True, "url": "/media/TICKET"} if path.startswith("/media/") else {"ok": False, "error": "File is not available"}

    def command(self, kind, **payload):
        self.raw.append((kind, payload))
        self.commands.append((kind, {k: v for k, v in payload.items()
                                     if k not in ("player", "seq", "session")}))
        if kind == "neighbor":
            return {"ok": True, "path": self.next_path}
        return {"ok": True}


def player():
    from vizgui.qmlbridge.localplay import LocalPlayer
    now = [1000.0]
    client, vlc = FakeClient(), FakeVlc()
    p = LocalPlayer(client, run=sync, vlc=vlc, relay=FakeRelay(), clock=lambda: now[0])
    return p, client, vlc, now


def test_what_went_on_elsewhere_meanwhile_doesnt_play_here_too():
    p, client, vlc, _ = player()
    client.take = lambda path, index, **_: {"ok": False, "reason": "elsewhere", "error": "It goes on on another screen"}
    p.play("/media/e01.mkv", 120, 0)
    assert vlc.started == [] and p.request["state"] == "failed" and "another screen" in p.request["error"]


def test_plays_a_server_file_through_the_relay_and_reports_progress():
    p, client, vlc, now = player()
    p.play("/media/e01.mkv", 120)
    assert vlc.started == [("http://127.0.0.1:5555/xTICKET", 120)]
    assert p.request["state"] == "starting"
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 130, "dur": 1300}
    p.poll()
    assert p.now["title"] == "e01.mkv" and p.now["state"] == "PLAYING" and p.request is None
    assert ("progress", {"path": "/media/e01.mkv", "pos": 130, "dur": 1300, "title": "e01.mkv",
                         "playing": True, "who": "main"}) in client.commands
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


class Remembers(FakeClient):
    """A server that keeps the place it's told, and says it when asked."""
    def __init__(self, knows=True):
        super().__init__()
        self.place, self.knows = 0, knows

    def request_media(self, path, player="vlc", saved=False):
        return {**super().request_media(path), **({"pos": self.place} if saved and self.knows else {})}

    def command(self, kind, **payload):
        if kind == "progress":
            self.place = payload["pos"]
        return super().command(kind, **payload)


def test_resume_goes_on_from_the_newest_place_not_the_one_the_page_loaded():
    """Reported: played from 25 s, closed at 122 s, and Resume on the page
    that was still open started at 25 s again."""
    p, _, vlc, now = player()
    p._client = client = Remembers()
    p.play("/media/e01.mkv", 25, saved=True)
    client.place = 25
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 122, "dur": 1312}
    p.poll()
    vlc.state = {"idle": True, "busy": False}
    p.poll()                                                 # the window was closed
    assert client.place == 122
    p.play("/media/e01.mkv", 25, saved=True)
    assert vlc.started[-1][1] == 122
    # While it plays: the server is told the place first, then asked.
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 130, "dur": 1312}
    p.poll()
    vlc.state["pos"] = 140
    now[0] += 3                                              # (not time for a report yet)
    p.poll()
    assert client.place == 130
    p.play("/media/e01.mkv", 25, saved=True)
    assert vlc.started[-1][1] == 140
    client.place = 0                                         # watched to the end elsewhere
    vlc.state = {"idle": True, "busy": False}
    p.now = {}
    p.play("/media/e01.mkv", 25, saved=True)
    assert vlc.started[-1][1] == 0 and not p._want
    p.play("/media/e01.mkv", 40)                             # an exact place stays exact
    assert vlc.started[-1][1] == 40
    p._client = Remembers(knows=False)                       # a server from before this
    p.play("/media/e02.mkv", 25, saved=True)
    assert vlc.started[-1][1] == 25


def test_a_finished_episode_is_recorded_and_the_next_one_plays():
    p, client, vlc, now = player()
    p.auto_next = True
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 1295, "dur": 1300}
    p.poll()
    vlc.state = {"idle": True, "busy": False}
    p.poll()
    assert ("progress", {"path": "/media/e01.mkv", "pos": 1300, "dur": 1300, "title": "e01.mkv",
                         "playing": False, "who": "main"}) in client.commands
    assert ("neighbor", {"path": "/media/e01.mkv", "step": 1}) in client.commands
    assert p.path == "/media/e02.mkv" and len(vlc.started) == 2


def test_the_log_explains_a_place_that_isnt_as_far_as_the_time_that_passed(caplog):
    """Closed at 76 s, 125 s after it was started: was it paused, or did it hang?"""
    caplog.set_level("INFO")
    p, _, vlc, now = player()

    def said():
        lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("VLC on this PC: ")]
        return [line[16:] for line in lines if "e01.mkv" not in line and "track list" not in line]

    def at(after, pos, state="PLAYING"):
        now[0] += after
        vlc.state = {"idle": False, "state": state, "pos": pos, "dur": 1300}
        p.poll()
    p.play("/media/e01.mkv")
    for step in ((4, 0), (1, 1), (10, 11), (3, 14, "PAUSED"), (40, 14, "PAUSED"), (1, 14), (10, 24)):
        at(*step)
    assert said() == ["plays at 0s, 4s after it was asked for", "paused at 14s", "plays on from 14s"]
    caplog.clear()
    at(5, 29), at(5, 29), at(5, 29), at(5, 34)               # it stood still for 10 s
    at(5, 339), at(5, 344)                                   # skipped in VLC itself
    assert said() == ["at 29s, not 39s: skipped in VLC, or it stood still",
                      "at 339s, not 39s: skipped in VLC, or it stood still"]
    caplog.clear()
    p.seek_to(600)                                           # by VizGui: said once
    at(1, 601), at(10, 611), at(5, 616)
    assert [line for line in said() if "stood still" in line] == []
    p.play("/media/e01.mkv")
    for n in range(60):
        at(10, 200 * n)
    assert len([line for line in said() if "stood still" in line]) == 20


def test_stopped_early_keeps_the_place_and_doesnt_skip_ahead():
    p, client, vlc, _ = player()
    p.auto_next = True
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 400, "dur": 1300}
    p.poll()
    vlc.state = {"idle": True, "busy": False}
    p.poll()
    assert client.commands[-1] == ("progress", {"path": "/media/e01.mkv", "pos": 400, "dur": 1300,
                                                "title": "e01.mkv", "playing": False, "who": "main"})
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
    said = []
    p.message.connect(lambda tone, text: said.append((tone, text)))
    p.play("/elsewhere/x.mkv")
    assert p.path == "/media/e02.mkv" and p.request is None      # that plays on
    assert [tone for tone, _ in said] == ["error"]
    assert "x.mkv" in said[0][1] and "not available" in said[0][1]


# ── the target menu ───────────────────────────────────────────────────────

class Controller(QObject):
    status_changed = Signal(dict)
    connection_changed = Signal(bool)
    error, refused = Signal(str), Signal(dict)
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


class LocalStub(QObject):
    changed, message = Signal(), Signal(str, str)
    player, auto_next, now, request = "p1", False, {}, None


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


def test_a_computer_for_anyone_again_asks_whos_there(monkeypatch):
    """Given to someone and back: it stayed that person's, also after a restart."""
    from vizgui import config, server_client
    monkeypatch.setattr(config, "save_config", lambda cfg: None)
    monkeypatch.setitem(config.CFG, "remote_server", {
        "host": "192.0.2.5", "token": "t", "cert": "c", "profile": "main"})

    def start():
        from vizgui.qmlbridge.backend import RemoteBackend
        controller = Controller(server_client.saved_remote())
        return RemoteBackend(controller, local=LocalStub()), controller

    def says(controller, **more):
        controller.status_changed.emit({**SERVER, **more})
    anyone, bobs = {"device": {"who": "", "sure": False}}, {"device": {"who": "b0b", "sure": True}}
    b, controller = start()
    says(controller, **anyone)
    assert b.picked() == "main"                              # someone picked here stays
    says(controller, **bobs)
    assert b.picked() == "b0b"
    says(controller)                                         # (an older server says nothing)
    assert b.picked() == "b0b"
    b, controller = start()                                  # it was closed when it was changed
    assert b.picked() == "b0b"
    says(controller, **anyone)
    assert b.picked() is None
    b.pick("b0b")                                            # Bob's there, but it isn't his
    says(controller, **anyone)
    b, controller = start()
    says(controller, **anyone)
    assert b.picked() == "b0b"
    says(controller, device={"who": "b0b", "sure": True})    # now it is
    says(controller, **anyone)
    assert b.picked() is None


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
    assert controller.sent[-1] == ("target", {"index": 0, "left": {
        "path": "/media/e01.mkv", "pos": 61, "player": local.player}})
    b.command("cast", path="/media/e02.mkv", resume=0)
    assert controller.sent[-1] == ("cast", {"path": "/media/e02.mkv", "resume": 0,
                                            "player": local.player})


# ── a desktop playing from the server counts as playing ───────────────────

def test_server_status_shows_a_desktop_playing_from_it(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    monkeypatch.setattr(E.history, "record", lambda *a, who: None)
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith("/media/"))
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
                                                       "dur": 3466, "title": "e04.mkv",
                                                       "playing": False, "who": "main"})


def test_picking_another_target_pauses_the_servers_vlc(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    vlc = FakeVlc()
    e.targets = {"vlc": vlc, "cast": FakeVlc()}
    targets = [{"type": "vlc", "name": "VLC (this PC)"}, {"type": "cast", "name": "TV", "addr": "192.0.2.21"}]
    remembered = []
    monkeypatch.setattr(e, "remember", lambda: remembered.append(True))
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


# ── late work never wins (R1) ─────────────────────────────────────────────
# A fake executor whose jobs only run, and only report back, when the test
# says so: each ordering is exact, with no threads or sleeps.

class Job:
    def __init__(self, fn, done):
        self.fn, self.done, self.ran, self.delivered = fn, done, False, False

    def run(self):                              # the worker does the work
        self.ran = True
        try:
            self.result = self.fn()
        except Exception as exc:
            self.result = {"error": str(exc)}

    def deliver(self):                          # the GUI thread gets the result
        self.delivered = True
        if self.done is not None:
            self.done(self.result)

    def finish(self):
        if not self.ran:
            self.run()
        self.deliver()


class Steps:
    def __init__(self):
        self.jobs = []

    def __call__(self, fn, done=None):
        self.jobs.append(Job(fn, done))

    def pending(self):
        return [j for j in self.jobs if not j.delivered]

    def drain(self):
        while self.pending():
            self.pending()[0].finish()


class Streams(FakeClient):
    """Each file gets its own stream link, so VLC's item says which it is."""
    def request_media(self, path, player="vlc"):
        return {"ok": True, "url": "/stream/" + os.path.basename(path)}


class Relay(FakeRelay):
    def add(self, server_path):
        return "http://127.0.0.1:5555" + server_path


def link(name):
    return "http://127.0.0.1:5555/stream/" + name


def stepped(auto_next=False):
    from vizgui.qmlbridge.localplay import LocalPlayer
    now, steps = [1000.0], Steps()
    client, vlc = Streams(), FakeVlc()
    p = LocalPlayer(client, run=steps, vlc=vlc, relay=Relay(), clock=lambda: now[0])
    p.auto_next = auto_next
    return p, client, vlc, steps, now


def reports(client, path=None):
    return [(c["path"], c["pos"]) for k, c in client.commands
            if k == "progress" and (path is None or c["path"] == path)]


def playing(vlc, name, pos, dur=1300, state="PLAYING"):
    vlc.state = {"idle": False, "state": state, "pos": pos, "dur": dur, "path": link(name)}


def test_a_late_answer_for_an_older_item_never_starts_it():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    a = steps.pending()[0]                      # the server is slow with A's stream
    p.play("/media/b.mkv")
    steps.pending()[1].finish()                 # B's answer comes first
    steps.drain()
    a.finish()                                  # then A's
    steps.drain()
    assert vlc.started == [(link("b.mkv"), 0)] and p.path == "/media/b.mkv"


def test_rapid_choices_start_only_the_last_one_whatever_order_answers_come_in():
    p, client, vlc, steps, _ = stepped()
    for name in ("a", "b", "c"):
        p.play(f"/media/{name}.mkv")
    for job in reversed(steps.pending()):
        job.finish()
    steps.drain()
    assert vlc.started == [(link("c.mkv"), 0)] and p.title == "c.mkv"


def test_a_start_still_queued_when_something_newer_is_picked_never_reaches_vlc():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.pending()[0].finish()                 # A's stream is known; its start is queued
    p.play("/media/b.mkv")
    steps.drain()
    assert vlc.started == [(link("b.mkv"), 0)]


@pytest.mark.parametrize("supersede", ["leave", "stop", "close"])
def test_switching_target_stop_or_close_during_startup_launches_nothing(supersede):
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv", 580)
    getattr(p, supersede)()
    steps.drain()
    assert vlc.started == [] and reports(client) == []     # no fabricated place either
    assert not p._timer.isActive() and not (p.request or {}).get("state") == "starting"


def test_a_start_that_got_through_just_before_a_target_switch_is_paused():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.pending()[0].finish()
    start = steps.pending()[0]
    start.run()                                 # the command is already out to VLC...
    p.leave()                                   # ...when another target is picked
    start.deliver()
    steps.drain()
    assert vlc.started == [(link("a.mkv"), 0)] and vlc.calls == ["pause_only"]
    assert not p._timer.isActive()


def test_stop_during_a_hung_start_cancels_it_and_stops_what_arrives_late():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.pending()[0].finish()
    hung = steps.pending()[0]
    hung.run()                                  # VLC takes its time to answer
    p.stop()
    assert p.request is None and p.path is None
    hung.deliver()
    steps.drain()
    assert vlc.calls == ["stop"] and reports(client) == []
    assert not p._timer.isActive()


def test_play_waits_until_the_server_said_where_it_goes_on():
    """Pressed right after this computer was picked again: nothing shows yet,
    and what VLC still has may be about to be dropped."""
    p, client, vlc, steps, _ = stepped()
    p.play("/media/e01.mkv")
    steps.drain()
    playing(vlc, "e01.mkv", 400)
    p.poll()
    steps.drain()
    p.leave()
    steps.drain()
    playing(vlc, "e01.mkv", 400, state="PAUSED")
    p.enter()                                   # the server hasn't answered
    before = list(vlc.calls)
    p.transport("playpause")
    p.transport("forward")
    steps.drain()
    assert vlc.calls == before
    p.transport("playpause")
    steps.drain()
    assert vlc.calls != before


@pytest.mark.parametrize("supersede", ["leave", "stop", "play"])
def test_next_asked_then_superseded_doesnt_play_the_answer(supersede):
    p, client, vlc, steps, _ = stepped()
    p.play("/media/e01.mkv")
    steps.drain()
    playing(vlc, "e01.mkv", 400)
    p.poll()
    steps.drain()
    client.next_path = "/media/e02.mkv"
    p.transport("next")
    neighbor = steps.pending()[0]
    if supersede == "play":
        p.play("/media/other.mkv")
    else:
        getattr(p, supersede)()
    neighbor.finish()
    steps.drain()
    assert link("e02.mkv") not in [u for u, _ in vlc.started]


def test_the_old_items_place_is_never_recorded_against_the_new_one():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 100)
    p.poll()
    steps.drain()
    playing(vlc, "a.mkv", 103)
    p.poll()
    late = steps.pending()[0]                   # a poll of A is out...
    p.play("/media/b.mkv", 580)                 # ...when B is picked
    late.finish()                               # A at 103 comes back late
    p.poll()                                    # B isn't in VLC yet: nothing to ask
    media = steps.pending()[0]
    media.finish()
    steps.pending()[0].finish()                 # B's start; VLC still shows A
    steps.drain()
    playing(vlc, "b.mkv", 581)
    p.poll()
    steps.drain()
    assert ("/media/b.mkv", 103) not in reports(client)
    assert reports(client, "/media/b.mkv") == [("/media/b.mkv", 581)]
    assert p.now["path"] == "/media/b.mkv" and p.now["pos"] == 581
    assert vlc.started[-1] == (link("b.mkv"), 580)


def test_back_to_vlc_here_shows_what_vlc_has_now_not_what_it_had():
    p, client, vlc, steps, _ = stepped(auto_next=True)
    p.play("/media/e01.mkv")
    steps.drain()
    playing(vlc, "e01.mkv", 1295)
    p.poll()
    steps.drain()
    p.leave()
    steps.drain()
    assert vlc.calls == ["pause_only"]
    vlc.state = {"idle": True, "busy": False}  # VLC was closed meanwhile
    p.enter()
    assert p.now == {}                          # no old PLAYING while VLC is asked
    steps.drain()
    assert p.now == {} and reports(client)[-1] == ("/media/e01.mkv", 1300)
    assert not any(k == "neighbor" for k, _ in client.commands)   # nobody watched it end


def test_back_to_vlc_here_shows_it_paused_where_it_was_left():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/e01.mkv")
    steps.drain()
    playing(vlc, "e01.mkv", 820)
    p.poll()
    steps.drain()
    p.leave()
    steps.drain()
    playing(vlc, "e01.mkv", 820, state="PAUSED")
    p.enter()
    steps.drain()
    assert p.now["state"] == "PAUSED" and p.now["pos"] == 820 and p._timer.isActive()


def test_a_stream_vlc_never_plays_is_reported_and_can_be_stopped():
    p, client, vlc, steps, now = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    vlc.state = {"idle": True, "busy": False}    # VLC opened it but isn't playing
    now[0] += 30
    p.poll()
    steps.drain()
    assert p.request["state"] == "starting"
    now[0] += 31
    p.poll()
    steps.drain()
    assert p.request["state"] == "failed" and "Stop" in p.request["error"]
    playing(vlc, "a.mkv", 2)                     # it started after all
    p.poll()
    steps.drain()
    assert p.request is None and p.now["state"] == "PLAYING"


def test_a_failed_start_says_why_and_a_retry_plays():
    p, client, vlc, steps, _ = stepped()
    vlc.start = lambda *a, **k: "VLC failed to start (see caster.log)"
    p.play("/media/a.mkv")
    steps.drain()
    assert p.request["state"] == "failed" and "VLC failed" in p.request["error"]
    del vlc.start                               # the class's start again
    p.play("/media/a.mkv")
    steps.drain()
    assert vlc.started == [(link("a.mkv"), 0)] and p.request["state"] == "starting"


def away(client):
    client.request_media = lambda path, player="vlc": {"error": "The server is restarting"}


def test_what_plays_is_followed_again_when_the_next_choice_cant_start():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 100)
    p.poll()
    steps.drain()
    away(client)
    said = []
    p.message.connect(lambda tone, text: said.append((tone, text)))
    p.play("/media/b.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 160)
    p.poll()
    steps.drain()
    assert p.now["path"] == "/media/a.mkv" and p.now["pos"] == 160 and p._timer.isActive()
    assert p.request is None and [tone for tone, _ in said] == ["error"]     # said once
    assert said[0][1].startswith("Couldn't start b.mkv: ")
    p.stop()
    steps.drain()
    assert reports(client)[-1] == ("/media/a.mkv", 160) and vlc.calls == ["stop"]
    sessions = [c["session"] for k, c in client.raw if k == "progress"]
    assert len(set(sessions)) == 1              # the same playback all along


def test_a_start_that_reaches_vlc_after_the_next_choice_failed_is_followed():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.pending()[0].finish()
    start = steps.pending()[0]
    start.run()                                 # on its way to VLC
    away(client)
    p.play("/media/b.mkv")
    steps.pending()[-1].finish()                # refused at once
    assert p.request["state"] == "failed"
    playing(vlc, "a.mkv", 3)
    start.deliver()
    steps.drain()
    assert p.now["path"] == "/media/a.mkv" and p._timer.isActive()
    assert p.request is None                    # b's failure doesn't stand over it


def test_stop_while_the_next_one_loads_stops_what_still_plays():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 100)
    p.poll()
    steps.drain()
    p.play("/media/b.mkv")
    p.stop()
    steps.drain()
    assert vlc.calls == ["stop"] and vlc.started == [(link("a.mkv"), 0)]


def test_stop_on_one_that_was_paused_before_it_played():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 0, state="PAUSED")
    p.poll()
    steps.drain()
    assert p.now["state"] == "PAUSED"
    p.stop()
    vlc.state = {"idle": True}
    steps.drain()
    p.poll()
    steps.drain()
    assert p.now == {}


def test_commands_reach_vlc_one_at_a_time_in_order():
    p, client, vlc, steps, _ = stepped()
    p.play("/media/a.mkv")
    steps.drain()
    playing(vlc, "a.mkv", 10)
    p.poll()
    steps.drain()
    p.transport("playpause")
    p.seek_to(300)
    p.key("volup")
    assert sum(1 for j in steps.pending() if j.ran is False) == 1   # one sent, two waiting
    steps.drain()
    assert vlc.calls == ["pause", ("seek_to", 300), ("volume", "up")]


def test_picking_vlc_here_again_refreshes_it():
    b, controller, local = backend()
    b.command("target", index=2)
    b.command("cast", path="/media/e01.mkv", resume=0)
    local._vlc.state = {"idle": False, "state": "PLAYING", "pos": 30, "dur": 1300}
    local.poll()
    b.command("target", index=0)
    local._vlc.state = {"idle": False, "state": "PAUSED", "pos": 30, "dur": 1300}
    b.command("target", index=2)
    assert b.status["now"]["state"] == "PAUSED"


# ── every desktop playing from the server counts (R3) ─────────────────────

@pytest.fixture
def server(monkeypatch):
    e = E.Engine(run_async=E.run_sync)
    recorded = []
    monkeypatch.setattr(E.history, "record", lambda *a, who: recorded.append(a))
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith("/media/"))
    clock = [100.0]
    monkeypatch.setattr(E.time, "monotonic", lambda: clock[0])

    def report(player, path, pos, playing, seq=None):
        p = {"path": path, "pos": pos, "dur": 3000, "title": os.path.basename(path),
             "playing": playing}
        if player is not None:
            p["player"] = player
        if seq is not None:
            p["seq"] = seq
        return e.web_do("progress", p)
    return e, report, clock, recorded


def test_one_desktop_stopping_doesnt_hide_another_still_playing(server):
    e, report, clock, _ = server
    report("aaaa", "/media/a.mkv", 100, True, 1)
    report("bbbb", "/media/b.mkv", 200, True, 1)
    report("bbbb", "/media/b.mkv", 210, False, 2)           # B stops before A reports again
    assert e.remote_playing() == {"title": "a.mkv", "pos": 100, "dur": 3000}


def test_two_desktops_watching_the_same_file_are_two_viewers(server):
    e, report, clock, _ = server
    report("aaaa", "/media/same.mkv", 100, True, 1)
    report("bbbb", "/media/same.mkv", 500, True, 1)
    report("bbbb", "/media/same.mkv", 505, False, 2)
    assert e.remote_playing()["pos"] == 100


def test_a_report_arriving_late_is_ignored(server):
    e, report, clock, recorded = server
    report("aaaa", "/media/a.mkv", 600, False, 5)          # stopped at 600
    assert report("aaaa", "/media/a.mkv", 590, True, 4) == {"ok": True, "stale": True}
    assert e.remote_playing() is None                       # still stopped
    assert recorded == [("/media/a.mkv", 600, 3000, "a.mkv")]  # its place isn't wound back


def test_a_desktop_that_stops_reporting_expires_and_one_that_reconnects_counts(server):
    e, report, clock, _ = server
    report("aaaa", "/media/a.mkv", 100, True, 1)
    clock[0] += 30
    report("bbbb", "/media/b.mkv", 200, True, 1)
    clock[0] += 31                                          # A silent for 61 s, B for 31
    assert e.remote_playing()["title"] == "b.mkv"
    clock[0] += 30
    assert e.remote_playing() is None
    report("cccc", "/media/a.mkv", 130, True, 1)            # A's app came back: a new player
    assert e.remote_playing()["title"] == "a.mkv"


def test_older_desktops_without_a_player_id_are_told_apart_by_file(server):
    e, report, clock, _ = server
    report(None, "/media/a.mkv", 100, True)
    report(None, "/media/b.mkv", 200, True)
    report(None, "/media/b.mkv", 210, False)
    assert e.remote_playing()["title"] == "a.mkv"
    report("not a valid id!", "/media/a.mkv", 110, False)   # an odd id: treated as older
    assert e.remote_playing() is None


def test_vlc_here_names_itself_and_counts_its_reports():
    p, client, vlc, now = player()
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 130, "dur": 1300}
    p.poll()
    now[0] += 20
    p.poll()
    sent = [c for k, c in client.raw if k == "progress"]
    assert len(sent) == 2 and sent[0]["player"] == sent[1]["player"]
    assert len(sent[0]["player"]) == 16 and sent[1]["seq"] > sent[0]["seq"]
    from vizgui.qmlbridge.localplay import LocalPlayer
    other = LocalPlayer(FakeClient(), run=sync, vlc=FakeVlc(), relay=FakeRelay())
    assert other.player != p.player                       # every run its own


@pytest.fixture
def update_restart(monkeypatch):
    from vizgui import service, updates
    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"active": "active"})
    restarted = []
    monkeypatch.setattr(service, "control", lambda action: restarted.append(action) or (True, ""))

    def attempt(answer):
        class Client:
            def connection_status(self):
                if isinstance(answer, Exception):
                    raise answer
                return answer
        return updates.restart_server_if_idle(connect=Client)
    return attempt, restarted


@pytest.mark.parametrize("answer", [
    TimeoutError("timed out"),                              # no answer in time
    ConnectionRefusedError("refused"),
    None, "garbage", [],                                    # nothing readable
    {"ok": False, "error": "unauthorized"},                 # refused
    {"error": "bad gateway"},                               # unsuccessful
    {"ok": True, "now": ["PLAYING"]},                       # malformed
])
def test_an_update_doesnt_restart_the_server_unless_sure_nothing_plays(update_restart, answer):
    attempt, restarted = update_restart
    assert "Couldn't check" in attempt(answer) and restarted == []


@pytest.mark.parametrize("answer", [
    {"ok": True, "now": {"state": "PLAYING"}},
    {"ok": True, "now": {"state": "paused"}},
    {"ok": True, "now": {"state": "BUFFERING"}},
    {"ok": True, "now": {}, "remote_playing": {"title": "a.mkv", "pos": 1, "dur": 2}},
])
def test_an_update_doesnt_restart_a_server_that_plays(update_restart, answer):
    attempt, restarted = update_restart
    assert "playing" in attempt(answer) and restarted == []


@pytest.mark.parametrize("answer", [
    {"ok": True, "now": {"state": ""}, "remote_playing": None},
    {"ok": True, "now": {}},
    {"ok": True},                                           # an older server says less
])
def test_an_update_restarts_an_idle_server_once(update_restart, answer):
    attempt, restarted = update_restart
    assert attempt(answer) == "" and restarted == ["restart"]


def test_restart_from_settings_is_the_users_call_even_while_something_plays():
    from vizgui.qmlbridge.server import ServerModel

    class Service:
        calls = []

        def status(self):
            return {"supported": True, "installed": True, "managed": True, "current": True,
                    "active": "active", "enabled": True}

        def control(self, action):
            self.calls.append(action)
            return True, "restarted"

    class Standalone(QObject):
        message = Signal(str, str)
        mode = "standalone"

        def refresh(self):
            pass
    svc = Service()
    ServerModel(Standalone(), run=sync, service=svc).control("restart")
    assert svc.calls == ["restart"]                         # asked in Settings, confirmed there


def test_a_paused_desktop_still_holds_its_stream_so_counts_as_playing():
    p, client, vlc, now = player()
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PAUSED", "pos": 300, "dur": 1300}
    p.poll()
    now[0] += 20                                            # paused: still says so, regularly
    p.poll()
    sent = [c for k, c in client.commands if k == "progress"]
    assert len(sent) == 2 and all(c["playing"] for c in sent)
    p.stop()
    assert client.commands[-1][1]["playing"] is False
