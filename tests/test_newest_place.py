"""A file's place belongs to whoever last started it or took it further.

Watched on one computer, continued on the server's screen and taken back, a
file goes on from the newest place; a player left paused on the way never
writes its old place over it. The laptop's VLC, the server's VLC and TV are
fakes that keep a position; the engine, history, LocalPlayer, RemoteBackend
and banners are the real ones."""
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import engine as E, history
from vizgui.playback.targets import parked, seek_parked
from vizgui.qmlbridge.backend import RemoteBackend
from vizgui.qmlbridge.localplay import LocalPlayer
from vizgui.qmlbridge.notices import NoticesModel
from vizgui.qmlbridge.playback import PlaybackModel
from test_local_vlc import sync
from test_qml_notices import Appearance, Updates
from engine_parts import patch_engine

E4, E5 = "/media/e04.mkv", "/media/e05.mkv"
SERVER_VLC, TV, LAPTOP = 0, 1, 2
DUR = 1300


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


class Vlc:
    """A VLC that keeps what it has open and where it is."""
    name = "VLC"

    def __init__(self):
        self.path, self.pos, self.state, self.calls = None, 0, "", []
        self.lag = False                 # says 0:00 for a while after a start

    def available(self):
        return True, ""

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.path, self.pos, self.state = path, 0 if self.lag else resume, "PLAYING"
        self.calls.append(("start", path.rsplit("/", 1)[-1], resume))
        return "playing"

    def status(self):
        if not self.path:
            return {"idle": True, "busy": False}
        return {"idle": False, "state": self.state, "pos": self.pos, "dur": DUR,
                "path": self.path, "file": self.path.rsplit("/", 1)[-1]}

    def pause(self):
        self.state = "PAUSED" if self.state == "PLAYING" else "PLAYING"

    def pause_only(self):
        self.state = "PAUSED"

    def seek_to(self, secs):
        self.pos = secs
        self.calls.append(("seek_to", secs))

    def seek(self, secs):
        self.pos += secs

    def stop(self):
        self.path, self.state = None, ""
        self.calls.append("stop")
        return True, ""

    def shutdown(self):
        pass

    def native_skip(self):
        return True

    def needs_advance_on_end(self):
        return False


class Tv(Vlc):
    name = "Cast"

    def status(self):
        st = Vlc.status(self)
        return st if st["idle"] else dict(st, content_id="http://192.0.2.9:1/" + self.path)

    def stop_left(self, device, content_id=None, handle=None):
        pos = self.pos
        self.stop()
        return {"stopped": True, "pos": pos, "live": False}


class Relay:
    def add(self, server_path):
        return "http://127.0.0.1:5555" + server_path

    def stop(self):
        pass


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(E.config, "CFG", {"auto_next": False, "targets": [
        {"type": "vlc", "name": "VLC"}, {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}]})
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith("/media/"))
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    clock = [1000.0]
    e = E.Engine(run_async=E.run_sync)
    e.targets = {"vlc": Vlc(), "cast": Tv()}
    e.set_target_index(SERVER_VLC)

    class Client:
        local = False

        def request_media(self, path, player="vlc"):
            return {"ok": True, "url": path}

        def command(self, kind, **payload):
            answer = e.web_do(kind, json.loads(json.dumps(payload)))
            return answer if isinstance(answer, dict) else {"ok": True}

    class Link(QObject):
        status_changed, connection_changed = Signal(dict), Signal(bool)
        error, server_restarted = Signal(str), Signal()

        def __init__(self):
            super().__init__()
            self.client = Client()

        def command(self, kind, **payload):
            self.client.command(kind, **payload)
            self.poll()

        def poll(self):
            self.status_changed.emit(dict(e.web_status(), server={"name": "nas"}))

    def computer():
        link = Link()
        vlc = Vlc()
        local = LocalPlayer(link.client, run=sync, vlc=vlc, relay=Relay(), clock=lambda: clock[0])
        b = RemoteBackend(link, local=local, clock=lambda: clock[0])
        m = NoticesModel(b, PlaybackModel(b), run=sync, updates=Updates(), appearance=Appearance())
        link.poll()
        return SimpleNamespace(link=link, b=b, m=m, local=local, vlc=vlc,
                               pick=lambda i: b.command("target", index=i),
                               offer=lambda: next((x for x in m.banners if x["id"] == "handoff"), None),
                               go_on=lambda: m.act("handoff", "continue"),
                               not_now=lambda: m.act("handoff", "dismiss"))
    h = SimpleNamespace(e=e, clock=clock, vlc=e.targets["vlc"], tv=e.targets["cast"],
                        laptop=computer(), computer=computer)

    def watch(player, to):
        """``player`` plays on to ``to``; everyone polls."""
        player.pos = to
        clock[0] += 20
        e._last_save = 0
        see()

    def see():
        e.poll_cast()
        for c in [h.laptop] + getattr(h, "more", []):
            c.local.poll()
            c.link.poll()
    h.watch, h.see = watch, see
    return h


def saved(path=E4):
    return history.load().get(path, {}).get("pos")


def on_the_laptop_then_server(h, path=E4, to=SERVER_VLC):
    """Your test: the laptop to 365, then the server's screen."""
    h.laptop.pick(LAPTOP)
    h.laptop.b.command("cast", path=path, resume=330)
    h.watch(h.laptop.vlc, 365)
    h.laptop.pick(to)
    h.laptop.go_on()
    h.see()


# ── there and back ────────────────────────────────────────────────────────

def test_there_and_back_with_the_same_file_goes_on_from_the_newest_place(home):
    h = home
    on_the_laptop_then_server(h)
    assert h.vlc.calls[-1] == ("start", "e04.mkv", 365) and h.laptop.vlc.state == "PAUSED"
    h.watch(h.vlc, 530)
    h.laptop.pick(LAPTOP)
    assert h.vlc.state == "PAUSED"                       # the server's VLC pauses, and
    assert saved() == 530                                # its place is saved
    assert h.laptop.vlc.pos == 530                       # ours is moved on, still paused
    assert h.laptop.vlc.state == "PAUSED"
    offer = h.laptop.offer()
    assert "8:50" in offer["body"] and "still playing" not in offer["body"]
    h.laptop.go_on()
    h.see()
    assert h.laptop.vlc.calls[-1] == ("start", "e04.mkv", 530)
    assert h.vlc.path is None and saved() == 530
    h.watch(h.laptop.vlc, 600)
    assert saved() == 600


def test_looking_at_the_paused_player_never_writes_its_old_place(home):
    h = home
    on_the_laptop_then_server(h)
    h.watch(h.vlc, 530)
    h.laptop.pick(LAPTOP)
    for _ in range(5):                                   # the three 367 s reports in the log
        h.clock[0] += 16
        h.see()
        assert saved() == 530


def test_play_pressed_in_vlc_itself_goes_on_from_the_newest_place(home):
    h = home
    on_the_laptop_then_server(h)
    h.watch(h.vlc, 530)
    h.laptop.pick(LAPTOP)
    h.laptop.not_now()
    h.laptop.vlc.pause()                                 # VLC's own button
    h.watch(h.laptop.vlc, 545)
    assert h.laptop.b.status["now"]["pos"] == 545 and saved() == 545


def test_there_and_back_after_another_episode_doesnt_resume_the_old_one(home):
    h = home
    on_the_laptop_then_server(h)
    h.laptop.b.command("cast", path=E5, resume=0)
    h.watch(h.vlc, 200)
    h.laptop.pick(LAPTOP)
    assert h.laptop.vlc.path is None and h.laptop.b.status["now"] == {}
    assert "3:20" in h.laptop.offer()["body"]
    h.laptop.go_on()
    assert h.laptop.vlc.calls[-1] == ("start", "e05.mkv", 200)
    assert (saved(E4), saved(E5)) == (365, 200)


def test_another_episode_that_already_ended_there_still_drops_the_old_one(home):
    h = home
    on_the_laptop_then_server(h)
    h.laptop.b.command("cast", path=E5, resume=0)
    h.watch(h.vlc, 200)
    h.vlc.stop()
    h.see()
    h.laptop.pick(LAPTOP)
    h.see()
    assert h.laptop.vlc.path is None and h.laptop.b.status["now"] == {}


def test_nothing_played_since_shows_it_paused_where_it_was(home):
    h = home
    h.laptop.pick(LAPTOP)
    h.laptop.b.command("cast", path=E4, resume=330)
    h.watch(h.laptop.vlc, 365)
    h.laptop.pick(SERVER_VLC)
    h.laptop.not_now()
    h.laptop.pick(LAPTOP)
    now = h.laptop.b.status["now"]
    assert (now["pos"], now["state"]) == (365, "PAUSED")
    assert not any(c[0] == "seek_to" for c in h.laptop.vlc.calls)


def test_back_and_forth_again(home):
    h = home
    on_the_laptop_then_server(h)
    h.watch(h.vlc, 530)
    h.laptop.pick(LAPTOP)
    h.laptop.not_now()                                   # both now paused
    h.laptop.vlc.pause()
    h.watch(h.laptop.vlc, 700)
    h.laptop.pick(SERVER_VLC)
    assert "11:40" in h.laptop.offer()["body"] and h.vlc.pos == 700
    h.laptop.go_on()
    h.see()
    assert h.vlc.calls[-1] == ("start", "e04.mkv", 700) and saved() == 700


def test_from_the_servers_tv_back_to_the_laptop(home):
    h = home
    on_the_laptop_then_server(h, to=TV)
    h.watch(h.tv, 530)
    h.laptop.pick(LAPTOP)
    assert h.tv.state == "PLAYING"                       # someone may be watching a TV
    assert "still playing on Den TV" in h.laptop.offer()["body"]
    h.watch(h.tv, 560)
    h.laptop.go_on()
    assert h.laptop.vlc.calls[-1] == ("start", "e04.mkv", 560) and h.tv.path is None


def test_between_the_servers_own_screens(home):
    h = home
    h.e.web_do("cast", {"path": E4, "resume": 330})
    h.watch(h.vlc, 365)
    h.laptop.pick(TV)
    h.laptop.go_on()
    h.watch(h.tv, 530)
    h.laptop.pick(SERVER_VLC)
    h.see()
    assert h.vlc.pos == 530 and saved() == 530           # not its old 365
    assert "still playing on Den TV" in h.laptop.offer()["body"]
    h.laptop.go_on()
    assert h.vlc.calls[-1] == ("start", "e04.mkv", 530)


def test_play_on_the_server_after_it_was_watched_further_on_the_laptop(home):
    h = home
    h.laptop.b.command("cast", path=E4, resume=330)
    h.watch(h.vlc, 365)
    h.laptop.pick(LAPTOP)                                # the server's VLC pauses
    h.laptop.not_now()
    h.laptop.b.command("cast", path=E4, resume=365)      # the same episode, from the library
    h.watch(h.laptop.vlc, 800)
    h.laptop.b.command("transport", action="playpause")
    h.vlc.stop()                                         # closing the old one saves nothing old
    h.see()
    assert saved() == 800
    h.e.web_do("cast", {"path": E4, "resume": 365})      # paused there, watched on here...
    h.watch(h.vlc, 370)
    h.e.web_do("transport", {"action": "playpause"})
    h.see()
    h.laptop.b.command("cast", path=E4, resume=800)
    h.watch(h.laptop.vlc, 900)
    h.e.web_do("transport", {"action": "playpause"})     # ...and Play pressed there again
    assert h.vlc.calls[-1] == ("start", "e04.mkv", 900)


def test_someone_elses_vlc_playback_isnt_paused(home):
    h = home
    h.e.web_do("cast", {"path": E5, "resume": 100})      # started from a phone
    h.see()
    h.laptop.pick(LAPTOP)
    assert h.vlc.state == "PLAYING"
    other = h.computer()
    h.more = [other]
    other.b.command("cast", path=E5, resume=100)         # or by another computer
    h.see()
    h.laptop.pick(SERVER_VLC)
    h.laptop.pick(LAPTOP)
    assert h.vlc.state == "PLAYING"
    other.pick(LAPTOP)
    assert h.vlc.state == "PAUSED"                       # its own pauses


# ── whose report counts ───────────────────────────────────────────────────

def report(e, player, pos, seq, session=1, path=E4, playing=True):
    p = {"path": path, "pos": pos, "dur": DUR, "title": "x", "playing": playing,
         "player": player, "seq": seq}
    if session is not None:
        p["session"] = session
    return e.web_do("progress", p)


@pytest.mark.parametrize("session", [1, None])           # None: dev11 and older
def test_a_stale_report_never_replaces_newer_progress(home, session):
    h = home
    report(h.e, "vm", 365, 1, session)
    h.e.web_do("cast", {"path": E4, "resume": 365})
    h.watch(h.vlc, 530)
    assert report(h.e, "vm", 367, 2, session) == {"ok": True, "stale": True}
    assert saved() == 530
    assert report(h.e, "vm", 540, 3, session) == {"ok": True}   # past it: that's progress
    assert saved() == 540


def test_a_stale_report_hours_later_is_still_stale(home, monkeypatch):
    h = home
    report(h.e, "vm", 365, 1)
    h.e.web_do("cast", {"path": E4, "resume": 365})
    h.watch(h.vlc, 530)
    later = E.time.monotonic() + 3 * 3600
    monkeypatch.setattr(E.time, "monotonic", lambda: later)
    assert report(h.e, "vm", 367, 2).get("stale") and saved() == 530


def test_starting_over_on_purpose_counts(home):
    h = home
    h.e.web_do("cast", {"path": E4, "resume": 330})
    h.watch(h.vlc, 530)
    assert report(h.e, "vm", 40, 1) == {"ok": True}      # a new start on the VM
    assert saved() == 40
    h.e.web_do("cast", {"path": E4, "resume": 0})        # and one on the server
    h.watch(h.vlc, 25)
    assert saved() == 25


def test_the_owner_may_go_back(home):
    h = home
    report(h.e, "vm", 600, 1)
    report(h.e, "vm", 300, 2)                            # rewound
    assert saved() == 300


# ── 0:00 while opening ────────────────────────────────────────────────────

def test_a_report_from_the_first_seconds_never_erases_the_place(home):
    h = home
    history.record(E4, 330, DUR)
    assert report(h.e, "vm", 0, 1, session=None) == {"ok": True}
    assert saved() == 330


def test_a_resume_says_its_place_until_vlc_gets_there(home):
    h = home
    history.record(E4, 330, DUR)
    h.laptop.vlc.lag = True
    h.laptop.pick(LAPTOP)
    h.laptop.b.command("cast", path=E4, resume=330)
    h.see()
    assert h.laptop.b.status["now"]["pos"] == 330 and saved() == 330
    h.laptop.vlc.stop()                                  # closed before it got there
    h.see()
    assert saved() == 330
    h.laptop.b.command("cast", path=E4, resume=330)
    h.laptop.vlc.pos = 331
    h.see()
    assert saved() == 331                                # there: said at once


def test_a_player_that_ignores_the_place_is_believed_after_a_while(home):
    h = home
    h.laptop.vlc.lag = True
    h.laptop.pick(LAPTOP)
    h.laptop.b.command("cast", path=E4, resume=330)
    h.see()
    h.watch(h.laptop.vlc, 22)
    h.watch(h.laptop.vlc, 42)
    assert h.laptop.b.status["now"]["pos"] == 42 and saved() == 42


def test_the_servers_player_leaves_the_place_alone_while_opening(home):
    h = home
    history.record(E4, 330, DUR)
    h.vlc.lag = True
    h.e.web_do("cast", {"path": E4, "resume": 330})
    h.see()
    h.laptop.pick(TV)                                    # switched away in the first second
    assert saved() == 330


# ── the paused player itself ──────────────────────────────────────────────

def test_only_our_paused_item_is_moved():
    v = Vlc()
    assert not parked(v, "/a")
    v.start("/a", ["/a"], False, 10)
    assert not seek_parked(v, "/a", 50) and v.pos == 10      # playing: hands off
    v.pause_only()
    assert not seek_parked(v, "/b", 50) and v.pos == 10      # the user opened something else
    assert seek_parked(v, "/a", 50) and v.pos == 50


def test_an_older_server_that_doesnt_know_the_question(home):
    h = home
    h.laptop.pick(LAPTOP)
    h.laptop.b.command("cast", path=E4, resume=330)
    h.watch(h.laptop.vlc, 365)
    h.laptop.pick(SERVER_VLC)
    h.laptop.not_now()
    h.laptop.local._client.command = lambda kind, **p: {"ok": True}
    h.laptop.pick(LAPTOP)
    assert h.laptop.b.status["now"]["pos"] == 365
