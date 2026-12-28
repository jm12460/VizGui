"""The device, server and network side of switching screens: what the
simulated house (virtual_house.py) only imitates. Fake go-chromecast, VLC and
HTTP only."""
import json
import threading
import urllib.request
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import engine as E, history, remote_controller, server, webremote
from vizgui.playback import targets as T
from vizgui.qmlbridge.notices import NoticesModel
from test_qml_notices import Appearance, Updates
from engine_parts import patch_engine

DEN = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}


class Caster:
    def __init__(self, running=True):
        self.running, self.pid = running, 1

    def poll(self):
        return None if self.running else 0

    def terminate(self):
        self.running = False


# ── the TV ────────────────────────────────────────────────────────────────

@pytest.fixture
def cast(monkeypatch):
    said = []
    monkeypatch.setattr(T, "gc", lambda *a, device=None, **k: (said.append((a, device)), (True, "Idle"))[1])
    c = T.CastTarget()
    c.device = {"addr": "192.0.2.1"}
    c.said = said
    return c


def test_a_start_is_ended_on_the_tv_it_was_for(cast):
    old, new = Caster(), Caster()
    cast.handle = new                                   # something newer plays on another TV
    cast.end_start(DEN, old)
    assert not old.running and new.running and cast.handle is new
    assert cast.said == [(("stop",), DEN)]
    cast.end_start(DEN, new)
    assert not new.running and cast.handle is None


def test_a_tv_isnt_starting_because_another_one_still_plays(cast):
    cast.handle, cast._handle_tv = Caster(), "192.0.2.1"
    assert cast.status()["busy"] is True
    cast.device = {"addr": "192.0.2.2"}
    assert cast.status()["busy"] is False


@pytest.mark.parametrize("running,content,lost", [
    (False, "http://192.0.2.77:9000/film.mp4", True),       # another computer
    (False, "dQw4w9WgXcQ", True),                           # an app on a phone
    (False, "http://192.0.2.9:4000/ours.mp4", False),       # may be ours
    (True, "http://192.0.2.77:9000/film.mp4", False)])      # ours still tries
def test_a_tv_that_went_to_someone_else(cast, running, content, lost):
    cast.handle, cast._fallback_host = Caster(running), "192.0.2.9"
    assert cast.lost_to(content) is lost


# ── VLC ───────────────────────────────────────────────────────────────────

class Vlc:
    """Misses pauses that come before it's ready."""
    def __init__(self, misses, state="PLAYING"):
        self.misses, self.state, self.asked = misses, state, 0

    def pause_only(self):
        self.asked += 1
        if self.asked > self.misses:
            self.state = "PAUSED"

    def status(self):
        return {"idle": self.state == "", "state": self.state}


@pytest.mark.parametrize("vlc,asked", [(Vlc(0), 1), (Vlc(1), 2), (Vlc(99), 4), (Vlc(99, ""), 1)])
def test_a_vlc_that_only_just_opened_something_is_paused(monkeypatch, vlc, asked):
    monkeypatch.setattr(T.time, "sleep", lambda s: None)
    T.pause_opening(vlc)
    assert vlc.asked == asked


# ── a slow TV, and people who don't wait for it ───────────────────────────

ATTIC = {"type": "cast", "name": "Attic TV", "addr": "192.0.2.2"}


@pytest.fixture
def slow(monkeypatch, tmp_path):
    """An engine whose device jobs wait until the test runs them."""
    for name in ("HISTORY_PATH", "CURRENT_PATH"):
        monkeypatch.setattr(history, name, str(tmp_path / name))
    monkeypatch.setattr(E.config, "CFG", {"targets": [DEN, ATTIC, {"type": "vlc", "name": "VLC"}],
                                          "auto_next": True})
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    jobs, log = [], []

    class Tv:
        name, handle = "Cast", None

        def available(self):
            return True, ""

        def start(self, path, *a):
            self.handle = Caster()
            log.append(("start", path))
            return "playing"

        def stop(self):
            log.append(("stop",))

        def end_start(self, device, handle=None):
            log.append(("end", device["name"], handle is not None))

        def status(self):
            return {"idle": True, "busy": True}

        def shutdown(self):
            pass

    e = E.Engine(run_async=lambda fn, done=None: jobs.append((fn, done)))
    e.targets = {"cast": Tv(), "vlc": SimpleNamespace(
        name="VLC", status=lambda: {"idle": True}, pause_only=lambda: log.append(("pause",)))}
    e.set_target_index(0)

    def work(count=None):
        while jobs and count != 0:
            fn, done = jobs.pop(0)
            result = fn()
            if done:
                done(result)
            count = None if count is None else count - 1
    work()
    return SimpleNamespace(e=e, jobs=jobs, log=log, work=work)


def test_a_stop_that_comes_late_is_for_the_tv_it_was_pressed_on(slow):
    slow.e.cast("/m/a.mkv")
    slow.work()
    slow.e.transport(slow.e.stop)
    slow.e.set_target_index(1)
    slow.work()
    assert ("end", "Den TV", True) in slow.log and ("stop",) not in slow.log


def test_a_stop_that_comes_late_leaves_what_was_started_since(slow):
    slow.e.cast("/m/a.mkv")
    slow.work()
    slow.e.transport(slow.e.stop)
    slow.e.cast("/m/b.mkv")
    slow.work()
    assert slow.log == [("start", "/m/a.mkv"), ("start", "/m/b.mkv")]     # (a start stops the TV itself)


def test_a_button_for_the_screen_picked_before_isnt_pressed_on_the_next(slow):
    pressed = []
    slow.e.targets["cast"].pause = lambda: pressed.append(1)
    slow.e.transport(slow.e.playpause)
    slow.e.set_target_index(1)
    slow.work()
    assert pressed == []


def test_a_start_left_before_it_was_sent_or_after(slow):
    slow.e.cast("/m/a.mkv")
    slow.e.set_target_index(2)                       # not sent yet: never started
    slow.work()
    assert ("start", "/m/a.mkv") not in slow.log and slow.log == [("end", "Den TV", False)]
    assert slow.e.web_status()["playback_request"]["state"] == "stopped"
    slow.e.set_target_index(0)
    slow.log.clear()
    slow.e.cast("/m/a.mkv")
    slow.work()                                      # sent, and still loading
    slow.e.set_target_index(2)
    slow.work()
    assert slow.log == [("start", "/m/a.mkv"), ("end", "Den TV", True)]


@pytest.mark.parametrize("state,plays_on", [({"idle": True}, False),
                                            ({"idle": False, "state": "PAUSED", "pos": 300}, True)])
def test_play_back_at_a_vlc_that_was_stopped_by_hand(slow, state, plays_on):
    e, vlc = slow.e, slow.e.targets["vlc"]
    pressed, started = [], []
    vlc.status = lambda: dict(state)
    vlc.pause = lambda: pressed.append(1)
    vlc.available = lambda: (True, "")
    vlc.start = lambda path, items, auto, resume=0, *a, **k: started.append((path, resume)) or "playing"
    e._parked = {"path": "/m/a.mkv", "pos": 300, "writer": e.places.writer, "audio": None,
                 "sub": None, "by": set(), "turn": -1, "hidden": True, "opening": False}
    e.set_target_index(2)
    slow.jobs.clear()                                # pressed before VLC was first asked
    e.transport(e.playpause)
    slow.work(4)
    assert (pressed, started) == (([1], []) if plays_on else ([], [("/m/a.mkv", 300)]))


@pytest.mark.parametrize("move_from,elsewhere,start", [
    (2, None, 900),            # the VLC it was left on knows better than the window's offer
    (2, 1100, 1100),           # watched further on another computer since
    (0, None, 100), (None, None, 100), (True, None, 100), (9, None, 100)])
def test_an_offer_from_just_before_a_jump_starts_where_vlc_was_left(
        slow, monkeypatch, move_from, elsewhere, start):
    patch_engine(monkeypatch, "web_path_ok", lambda p: True)
    e, asked = slow.e, []
    e.targets["cast"].start = lambda path, items, auto, resume=0, *a, **k: (
        asked.append(resume), "playing")[1]
    e.places.new_turn("/m/a.mkv")
    e._parked = {"path": "/m/a.mkv", "pos": 900, "writer": e.places.writer, "audio": None,
                 "sub": None, "by": set(), "turn": 1, "hidden": False, "opening": False}
    if elsewhere:
        e.places.record("/m/a.mkv", elsewhere, 1300, "A", "player:x:1")
    e.web_do("cast", {"path": "/m/a.mkv", "resume": 100, "move_from": move_from})
    slow.work()
    assert asked == [start]


def test_only_one_routine_poll_waits_for_a_tv_thats_gone(slow, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(E.time, "monotonic", lambda: now[0])
    for _ in range(5):
        slow.e.poll_cast(routine=True)
        now[0] += 3
    assert len(slow.jobs) == 1
    slow.e.poll_cast()                               # after a command: always asked
    assert len(slow.jobs) == 2
    slow.jobs.clear()                                # an answer that never comes
    now[0] += slow.e.POLL_PATIENCE
    slow.e.poll_cast(routine=True)
    assert len(slow.jobs) == 1


def test_a_failed_start_isnt_taken_for_what_the_tv_shows(slow, monkeypatch):
    monkeypatch.setattr(E.probe, "probe", lambda p: {"duration": 95, "chapters": []})
    slow.e.targets["cast"].start = lambda *a: "couldn't start"
    slow.e.cast("/m/a.mkv")
    slow.work()
    slow.e._poll_done({"idle": False, "state": "PLAYING", "pos": 446, "dur": 900,
                       "file": "holiday.mp4", "content_id": "http://192.0.2.77:1/holiday.mp4"})
    slow.e.remember()
    assert history.place("/m/a.mkv") is None and slow.e.web_status()["now"]["path"] == ""
    assert slow.e.source_duration() == 0 and slow.e.now_title is None       # nor its length
    assert slow.e.web_status()["playback_request"]["state"] == "failed"


def test_a_computer_that_goes_on_with_what_vlc_was_left_at_gets_its_place(slow):
    e, answers = slow.e, []
    e.places.new_turn("/m/a.mkv")
    e._parked = {"path": "/m/a.mkv", "pos": 225, "writer": e.places.writer, "audio": None,
                 "sub": None, "by": set(), "turn": 1, "hidden": False, "opening": False}
    e.take_left({"path": "/m/a.mkv", "index": 2}, answers.append)
    e.take_left({"path": "/m/b.mkv", "index": 2}, answers.append)
    assert answers == [{"ok": True, "pos": 225}, {"ok": True}]


# ── the server ────────────────────────────────────────────────────────────

def headless(take):
    c = server.HeadlessController.__new__(server.HeadlessController)
    c.call = lambda fn, *args, **k: fn(*args)
    c.screens = SimpleNamespace(of=lambda who: SimpleNamespace(
        take_left=take, kept_from=lambda kind, p: None, web_do=lambda kind, p: {"ok": True, "did": kind}))
    return c


def test_taking_over_waits_for_the_tvs_answer():
    c = headless(lambda p, reply: threading.Timer(0.05, reply, [{"ok": True, "pos": p["index"]}]).start())
    assert c.web_dispatch("take", {"index": 7}) == {"ok": True, "pos": 7}


def test_taking_over_from_a_tv_that_never_answers(monkeypatch):
    c = headless(lambda p, reply: None)
    c.TAKE_S = 0.05
    assert c.web_dispatch("take", {}) == {"ok": True}       # goes on from where it was last seen


def test_what_plays_now_is_apart_from_the_history(monkeypatch):
    items = [{"path": "/m/a.mkv", "pos": 400, "playing": True}, {"path": "/m/b.mkv", "pos": 50}]
    monkeypatch.setattr(webremote, "web_path_ok", lambda p: True)
    httpd = webremote.start_web_server(SimpleNamespace(web_history=lambda who, sure: items), 0)
    try:
        handler = httpd.RequestHandlerClass
        monkeypatch.setattr(webremote.access, "asker", lambda *a: {"who": "", "sure": True})
        monkeypatch.setattr(handler, "_refused", lambda self, *a, **k: False)
        with urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_address[1]}/api/history",
                                    timeout=5) as r:
            answer = json.load(r)
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert answer["items"] == [items[1]] and answer["playing"] == items[0]


# ── commands on a slow network ────────────────────────────────────────────

@pytest.fixture
def link(monkeypatch):
    QApplication.instance() or QApplication([])
    pending, sent, clock = [], [], [0.0]
    monkeypatch.setattr(remote_controller, "run_async", lambda fn, done: pending.append((fn, done)))
    monkeypatch.setattr(remote_controller.time, "monotonic", lambda: clock[0])
    r = remote_controller.RemoteController(SimpleNamespace(
        connection_status=lambda: {}, command_for_server=lambda s, kind, **p: sent.append(kind)
        or {"ok": True}))
    r.connected, r._server, r._polling = True, {"id": "x"}, True    # (polling: no refreshes here)
    yield SimpleNamespace(remote=r, pending=pending, sent=sent, clock=clock)
    r.close()


def test_commands_arrive_in_the_order_they_were_given(link):
    link.remote.command("target", index=1)
    link.remote.command("cast", path="/m/a.mkv")
    link.remote.command("jump", secs=5)
    while link.pending:
        assert len(link.pending) == 1                       # one on its way at a time
        fn, done = link.pending.pop()
        done(fn())
    assert link.sent == ["target", "cast", "jump"]


def test_a_command_that_waited_too_long_isnt_sent(link):
    errors = []
    link.remote.error.connect(errors.append)
    link.remote.command("transport", action="playpause")
    link.remote.command("transport", action="stop")
    link.clock[0] = link.remote.TOO_LATE + 1                # the first took that long to fail
    link.pending.pop()[1]({"error": "timed out"})
    fn, done = link.pending.pop()
    done(fn())
    assert link.sent == [] and errors[0] == "timed out" and "not sent" in errors[1]
    link.remote.command("transport", action="playpause")
    link.pending.pop()[0]()
    assert link.sent == ["transport"]


# ── "Continue here" ───────────────────────────────────────────────────────

class Backend(QObject):
    statusChanged = Signal(dict)
    refused = Signal(dict)
    mode, status = "connected", {}

    def __init__(self):
        super().__init__()
        self.sent = []

    def command(self, kind, **p):
        self.sent.append((kind, p))

    def picked(self):
        return None


TARGETS = [DEN, {"type": "vlc", "name": "VLC on nas"}, {"type": "cast", "name": "Attic TV"},
           {"type": "local_vlc", "name": "VLC on this PC"}]
IDLE = {"now": {}, "playback_request": {}}
PLAYS = {"now": {"title": "S01E04.mkv", "path": "/m/S01E04.mkv", "pos": 300, "state": "PLAYING"}}
LOADS = {"now": {"title": "S01E04.mkv", "path": "/m/S01E04.mkv", "pos": 300, "state": ""},
         "playback_request": {"state": "starting"}}


@pytest.fixture
def window():
    QApplication.instance() or QApplication([])
    b = Backend()
    played = []
    n = NoticesModel(b, SimpleNamespace(play=lambda *a: played.append(a)), run=lambda *a: None,
                     updates=Updates(), appearance=Appearance())

    def on(index, what):
        b.status = dict(what, target_index=index, targets=TARGETS)
        b.statusChanged.emit(b.status)
        return next((x["body"] for x in n.banners if x["id"] == "handoff"), None)
    return SimpleNamespace(on=on, notices=n, backend=b)


def test_an_offer_goes_along_to_the_next_screen(window):
    window.on(0, PLAYS)
    assert "still playing on Den TV" in window.on(1, IDLE)
    assert "still playing on Den TV" in window.on(3, IDLE)
    assert window.notices._handoff["from"] == 0 and window.notices._handoff["to"] == 3
    window.notices.act("handoff", "dismiss")
    assert window.on(2, IDLE) is None                        # turned down: not asked again


def test_what_was_still_loading_is_offered_too(window):
    window.on(0, LOADS)
    assert window.on(2, IDLE) == "It was still loading on Den TV."
    assert window.notices._handoff["pos"] == 300
    assert "still playing" not in window.on(3, IDLE)         # it was cancelled there


def test_the_server_goes_on_loading_when_this_pcs_own_vlc_is_picked(window):
    window.on(0, LOADS)
    assert "still playing on Den TV" in window.on(3, IDLE)


def test_a_start_in_this_pcs_vlc_is_offered_elsewhere(window):
    window.on(3, {"now": {}, "playback_request": {"state": "starting", "title": "S01E04.mkv",
                                                  "path": "/m/S01E04.mkv", "pos": 300}})
    assert window.on(0, IDLE) == "It was still loading on VLC on this PC."


def test_nothing_is_offered_for_what_was_stopped_or_failed(window):
    window.on(0, PLAYS)
    window.on(0, IDLE)
    assert window.on(1, IDLE) is None
    window.on(0, LOADS)
    window.on(0, {"now": {}, "playback_request": {"state": "failed"}})
    assert window.on(1, IDLE) is None
