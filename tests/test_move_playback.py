"""Switching target while a TV plays, and "Continue here": playback moves, it
is never doubled. Fake players and a fake go-chromecast only: no real TV, VLC
or user history."""
import os
from unittest import mock

import pytest
from PySide6.QtWidgets import QApplication

from vizgui import engine as E, history
from vizgui.playback import targets as T
from test_local_vlc import SERVER, Steps, backend
from test_qml_notices import ids, model

EP, NEXT = "/media/e04.mkv", "/media/e05.mkv"
TARGETS = [{"type": "cast", "name": "Den TV", "addr": "192.0.2.1", "cast_port": "8009"},
           {"type": "vlc", "name": "VLC"},
           {"type": "cast", "name": "Attic TV", "addr": "192.0.2.2", "cast_port": "8010"}]
CONTENT = "http://192.0.2.9:4000/?media_file=e04.mkv&live=false"


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


class Player:
    def __init__(self, kind, log):
        self.name = self.kind = kind
        self.log, self.state = log, {"idle": True, "busy": False}
        self.left = {"stopped": True, "pos": 900, "live": False}
        self.usable = (True, "")

    def available(self):
        return self.usable

    def status(self):
        return dict(self.state)

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.log.append((self.kind, "start", path, resume))
        return "playing"

    def stop(self):
        self.log.append((self.kind, "stop"))
        return True, ""

    def stop_left(self, device, content_id=None, handle=None):
        self.log.append((self.kind, "stop_left", device["name"], content_id))
        return dict(self.left)

    def shutdown(self):
        self.log.append((self.kind, "shutdown"))

    def pause_only(self):
        self.log.append((self.kind, "pause_only"))

    def needs_advance_on_end(self):
        return True


@pytest.fixture
def rig(monkeypatch, tmp_path):
    """An engine whose Den TV plays EP at 820 of 1300 s."""
    monkeypatch.setattr(history, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(E.config, "CFG", {"targets": TARGETS, "auto_next": True})
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    monkeypatch.setattr(E, "web_path_ok", lambda p: p.startswith("/media/"))
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "next_file", lambda p: NEXT)
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    log, said = [], []
    e = E.Engine(run_async=E.run_sync, on_status=said.append)
    e.targets = {"cast": Player("cast", log), "vlc": Player("vlc", log)}
    e.set_target_index(0)
    e._now_path, e.now_title = EP, "e04.mkv"
    playing(e, 820)
    log.clear()
    said.clear()
    return e, log, said


def playing(e, pos, dur=1300, content=CONTENT):
    e.targets["cast"].state = {"idle": False, "state": "PLAYING", "pos": pos, "dur": dur,
                               "file": "e04.mkv", "content_id": content}
    e.poll_cast()


def go_on(e, move_from=0, path=EP, resume=820):
    return e.web_do("cast", {"path": path, "resume": resume, "move_from": move_from})


# ── picking another target ────────────────────────────────────────────────

@pytest.mark.parametrize("to", [1, 2])
@pytest.mark.parametrize("pos", [820, 1290])
def test_picking_another_target_leaves_the_tv_playing_and_starts_nothing(rig, to, pos):
    e, log, said = rig
    playing(e, pos)
    e.targets["cast"].state = {"idle": True, "busy": False}      # what Attic TV answers
    e.set_target_index(to)
    e.poll_cast()
    assert log == []                         # no shutdown under the TV, no next episode
    assert not any(said)                     # and no "The TV stopped playback"
    assert (e._playback_request or {}).get("state") != "interrupted"
    assert history.load()[EP]["pos"] == pos  # its place is saved


def test_vlc_paused_by_a_switch_isnt_reported_as_stopped_by_the_tv(rig):
    e, log, said = rig
    e.set_target_index(1)
    e.targets["vlc"].state = {"idle": False, "state": "PLAYING", "pos": 7, "dur": 1300, "path": EP}
    e.poll_cast()
    e.targets["cast"].state = {"idle": True, "busy": False}
    e.set_target_index(0)
    assert log == [("vlc", "pause_only")] and not any(said)


def test_back_on_the_tv_tracks_what_it_still_plays(rig):
    e, log, said = rig
    e.set_target_index(1)
    playing_now = dict(e.targets["cast"].state, pos=950)
    e.targets["cast"].state = playing_now
    e.set_target_index(0)
    now = e.web_status()["now"]
    assert (now["path"], now["pos"], now["state"]) == (EP, 950, "PLAYING")
    assert history.current()["path"] == EP and log == []


def test_back_on_a_tv_someone_else_cast_to_adopts_nothing_of_ours(rig):
    e, log, said = rig
    e.set_target_index(1)
    e.targets["cast"].state = {"idle": False, "state": "PLAYING", "pos": 5, "dur": 60,
                               "content_id": "http://192.0.2.50:1/other", "file": "other.mp4"}
    e.set_target_index(0)
    assert e._now_path is None and history.load()[EP]["pos"] == 820


def test_the_first_target_pick_keeps_what_a_restart_recovers_from(rig):
    history.set_current(EP, "e04.mkv", 0)
    e = E.Engine(run_async=lambda fn, done=None: None)
    e.set_target_index(1)
    assert history.current()["path"] == EP


# ── continue here, on another of the server's targets ─────────────────────

@pytest.mark.parametrize("to,kind", [(1, "vlc"), (2, "cast")])
def test_continue_here_stops_the_tv_then_plays_on_from_where_it_is_now(rig, to, kind):
    e, log, said = rig
    e.targets["vlc"].state = e.targets["cast"].state = {"idle": True, "busy": True}
    e.set_target_index(to)
    assert go_on(e)["ok"]
    assert log == [("cast", "stop_left", "Den TV", CONTENT), (kind, "start", EP, 900)]
    assert history.load()[EP]["pos"] == 900


def test_a_converted_streams_place_counts_from_where_it_was_started(rig):
    e, log, said = rig
    e._resume_base, e.now_live = 600, True
    e.targets["cast"].left = {"stopped": True, "pos": 250, "live": True}
    e.set_target_index(1)
    go_on(e)
    assert log[-1] == ("vlc", "start", EP, 850)


def test_not_now_leaves_the_tv_alone(rig):
    e, log, said = rig
    e.set_target_index(1)
    assert e.web_do("cast", {"path": "/media/other.mkv", "resume": 0})["ok"]
    assert log == [("vlc", "start", "/media/other.mkv", 0)]


def test_a_tv_that_ended_or_plays_someone_elses_is_not_waited_for(rig):
    e, log, said = rig
    e.targets["cast"].left = {"stopped": False}
    e.set_target_index(1)
    go_on(e)
    assert log[-1] == ("vlc", "start", EP, 820) and e.web_status()["still_playing"] == ""


def test_a_tv_that_doesnt_answer_is_named_and_playback_still_moves(rig):
    e, log, said = rig
    e.targets["cast"].left = {"stopped": False, "error": "timeout"}
    e.set_target_index(1)
    go_on(e)
    assert log[-1] == ("vlc", "start", EP, 820)
    assert e.web_status()["still_playing"] == "Den TV"
    e.set_target_index(0)
    assert e.web_status()["still_playing"] == ""


def test_the_tv_isnt_stopped_when_the_new_target_cant_play(rig):
    e, log, said = rig
    e.set_target_index(1)
    e.targets["vlc"].usable = (False, "VLC isn't installed")
    assert go_on(e)["ok"] is False
    assert log == []


@pytest.mark.parametrize("move_from,path", [(2, EP), (0, NEXT), ("0", EP), (True, EP), (None, EP)])
def test_only_what_was_left_on_that_tv_is_stopped(rig, move_from, path):
    e, log, said = rig
    e.set_target_index(1)
    go_on(e, move_from, path)
    assert log == [("vlc", "start", path, 820)]


@pytest.mark.parametrize("meanwhile", ["stop", "switch", "play"])
def test_something_newer_while_the_tv_stops_wins(rig, meanwhile):
    e, log, said = rig
    e.set_target_index(1)
    steps = e._run = Steps()
    go_on(e)
    stopping = steps.pending()[0]
    if meanwhile == "stop":
        e.web_do("transport", {"action": "stop"})
    elif meanwhile == "switch":
        e.set_target_index(2)
    else:
        e.web_do("cast", {"path": NEXT, "resume": 0})
    stopping.finish()
    steps.drain()
    assert ("vlc", "start", EP, 900) not in log


# ── the TV itself: the right device, and only our session ─────────────────

def left_tv(monkeypatch, status, stop=(True, "")):
    calls = []

    def gc(*args, timeout=15, device=None):
        calls.append((args[0], device["addr"]))
        return status if args[0] == "status" else stop
    monkeypatch.setattr(T, "gc", gc)
    return T.CastTarget(), calls


LINE = f"Default Media Receiver (PLAYING), [{CONTENT}], time remaining=900s/1300s, volume=0.2"


def test_stop_left_stops_that_tv_and_says_where_it_was(monkeypatch):
    cast, calls = left_tv(monkeypatch, (True, LINE))
    cast.handle = handle = mock.Mock()
    assert cast.stop_left(TARGETS[0], CONTENT, handle) == {"stopped": True, "pos": 900, "live": False}
    assert calls == [("status", "192.0.2.1"), ("stop", "192.0.2.1")]
    handle.terminate.assert_called_once()


def test_stop_left_spares_a_newer_casts_stream(monkeypatch):
    cast, _ = left_tv(monkeypatch, (True, LINE))
    cast.handle = newer = mock.Mock()
    cast.stop_left(TARGETS[0], CONTENT, mock.Mock())
    newer.terminate.assert_not_called()
    cast.handle = None


@pytest.mark.parametrize("status,error", [
    ((True, "Idle, volume=0.2"), False),
    ((True, LINE.replace("192.0.2.9:4000", "192.0.2.50:1")), False),     # another sender
    ((False, "context deadline exceeded"), True)])
def test_stop_left_touches_nothing_that_isnt_ours(monkeypatch, status, error):
    cast, calls = left_tv(monkeypatch, status)
    got = cast.stop_left(TARGETS[0], CONTENT)
    assert got["stopped"] is False and bool(got.get("error")) is error
    assert calls == [("status", "192.0.2.1")]


def test_gc_can_address_a_tv_that_isnt_the_active_one(monkeypatch):
    from vizgui import chromecast
    ran = []
    monkeypatch.setattr(chromecast.subprocess, "run",
                        lambda cmd, **k: ran.append(cmd) or mock.Mock(stdout="", stderr="", returncode=0))
    monkeypatch.setattr(chromecast.config, "TV_IP", "192.0.2.1")
    monkeypatch.setattr(chromecast.config, "CAST_PORT", "8009")
    chromecast.gc("status")
    chromecast.gc("stop", device=TARGETS[2])
    assert [c[2:5:2] for c in ran] == [["192.0.2.1", "8009"], ["192.0.2.2", "8010"]]


# ── continue here, on "VLC on this PC" of another computer ────────────────

def on_the_tv(path=EP, pos=820, index=0):
    return dict(SERVER, target_index=index,
                now={"title": os.path.basename(path), "path": path, "state": "PLAYING",
                     "pos": pos, "dur": 1300})


def test_vlc_here_takes_over_from_the_servers_tv_at_its_place_now():
    b, controller, local = backend()
    controller.status_changed.emit(on_the_tv())
    b.command("target", index=2)
    assert controller.sent == []                             # picking it stops nothing
    controller.status_changed.emit(on_the_tv(pos=900))       # the banner was up a while
    b.command("cast", path=EP, resume=820, move_from=0)
    assert controller.sent == [("transport", {"action": "stop", "path": EP})]
    assert local._vlc.started[-1][1] == 900


@pytest.mark.parametrize("now,payload", [
    (on_the_tv(NEXT), {"move_from": 0}),                     # the TV went on to the next one
    (on_the_tv(index=1), {"move_from": 0}),                  # the server's target changed
    (on_the_tv(), {})])                                      # just played, not continued
def test_vlc_here_stops_the_tv_only_when_taking_over_from_it(now, payload):
    b, controller, local = backend()
    b.command("target", index=2)
    controller.status_changed.emit(now)
    b.command("cast", path=EP, resume=820, **payload)
    assert controller.sent == [] and local._vlc.started[-1][1] == 820


def test_the_server_ignores_a_stop_meant_for_something_no_longer_playing(rig):
    e, log, said = rig
    e.web_do("transport", {"action": "stop", "path": NEXT})
    assert log == []
    e.web_do("transport", {"action": "stop", "path": EP})
    assert log[0] == ("cast", "stop")


# ── the banner ────────────────────────────────────────────────────────────

def seen(index, now=None, extra=None):
    targets = [{"name": "Den TV (Cast)", "type": "cast"}, {"name": "VLC on nas", "type": "vlc"},
               {"name": "VLC on this PC", "type": "local_vlc"}]
    return {"ok": True, "target_index": index, "targets": targets, "now": now or {}, **(extra or {})}


@pytest.mark.parametrize("was,to,state,still", [
    (0, 1, "PLAYING", True), (0, 2, "PLAYING", True), (1, 2, "PLAYING", True),
    (0, 1, "PAUSED", False), (1, 0, "PLAYING", False), (2, 0, "PLAYING", False)])
def test_the_banner_says_when_the_old_screen_still_plays(was, to, state, still):
    m, b, _, _ = model()
    b.statusChanged.emit(seen(was, {"title": "e04.mkv", "path": EP, "pos": 820, "state": state}))
    b.statusChanged.emit(seen(to))
    body = ids(m, "handoff")[0]["body"]
    assert ("still playing on" in body) is still and ("stops it there" in body) is still
    m.act("handoff", "continue")
    assert b.sent[-1] == ("cast", {"path": EP, "resume": 820, "move_from": was})


def test_a_tv_that_couldnt_be_stopped_gets_a_banner_until_it_clears():
    m, b, _, _ = model()
    b.statusChanged.emit(seen(1, extra={"still_playing": "Den TV"}))
    banner, actions = ids(m, "still_playing")
    assert banner["title"] == "Den TV may still be playing" and actions == ["dismiss"]
    m.act("still_playing", "dismiss")
    b.statusChanged.emit(seen(1, extra={"still_playing": "Den TV"}))
    assert m.banners == []                                   # said once
    b.statusChanged.emit(seen(1))
    assert m.banners == []
