"""What the second review found (2026-12-30): the same promises as in
test_other_computers_review.py, in the orders its tests didn't have."""
import contextvars
import threading
import time

import pytest

from vizgui import access, computers, config, history
from vizgui.server_client import ServerConnectionError
from test_local_vlc import SERVER, backend, qapp   # noqa: F401
from test_other_computers import Player, home, pc, playing, ready, until   # noqa: F401
from test_other_computers_review import PLAY, link_with, starts
from test_screens import BED, DEN, VLC, Server, episodes, place   # noqa: F401

URL = "http://127.0.0.1:5/media/x"


# ── who asked ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("may", [True, False])
@pytest.mark.parametrize("kind, what", [("jump", {"secs": 900}), ("transport", {"action": "forward"})])
def test_a_skip_that_waits_for_the_start_is_still_theirs(home, may, kind, what):     # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    ann, plays = home.client("main"), lap.vlc.plays
    lap.vlc.plays = lambda path, pos: plays(path, pos, "BUFFERING")
    lap.client.command("cast", path=home.files[0], index=i, resume=0)
    until(lambda: starts(lap))
    ann.command("target", index=i)
    ann.command(kind, **what)
    until(lambda: home.controller.screens.on(i)._skip_to)
    if not may:
        access.set_people(i, ["b0b"])
    lap.vlc.at(3)
    if may:
        until(lambda: [s for s in lap.vlc.said if s[0] == "seek_to"])
    else:
        time.sleep(0.5)
        assert not [s for s in lap.vlc.said if s[0] == "seek_to"]


@pytest.mark.parametrize("may", [True, False])
def test_the_next_one_isnt_opened_for_someone_who_lost_the_screen_meanwhile(home, may):      # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["cid"])
    playing(home, lap, i, by=home.client("cid"), at=1295)
    fetch, asked = lap.client.request_media, []

    def slow(path, **options):
        asked.append(path)
        if not may:
            access.set_people(i, ["b0b"])
        return fetch(path, **options)
    lap.client.request_media = slow
    lap.vlc.says = {"idle": True, "busy": False}
    until(lambda: asked == [home.files[1]])
    if may:
        until(lambda: len(starts(lap)) == 2)
    else:
        time.sleep(0.5)
        assert len(starts(lap)) == 1


def test_continue_here_asked_for_again_is_the_last_ones():
    """The one it was asked from first may be someone else's by then."""
    from vizgui.screens import ELSEWHERE, ScreenEngine
    engine, waits, said = ScreenEngine.__new__(ScreenEngine), [], []
    engine.__dict__.update(_giving=None, _gave=None, _launch_generation=1, _np_pos=0, _resume_base=0,
                           now_live=False, _now_path="/a", _saw_playing=False, target="vlc")
    for name, value in (("playback_position", lambda: 5), ("_cancel_start", lambda: None),
                        ("_stopping", lambda: None), ("_name_of", lambda left: "Den"),
                        ("poll_cast", lambda: None), ("_is_starting", lambda: False)):
        setattr(engine, name, value)
    engine._run = lambda fn, done: waits.append((contextvars.copy_context(), done))
    left = {"path": "/a", "title": "a"}
    for who in ("first", "second"):
        token = computers.ASKED.set(who)
        engine.give_up(left, 5, lambda pos, error, who=who: said.append((who, computers.ASKED.get(), error)))
        computers.ASKED.reset(token)
    context, done = waits[0]
    context.run(done, None)
    assert said == [("first", "first", ELSEWHERE), ("second", "second", "")]


# ── places ─────────────────────────────────────────────────────────────────

def test_a_failed_take_over_doesnt_make_an_old_place_count(home):       # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    playing(home, lap, i, at=300)
    lap.client.command("transport", action="playpause")
    until(lambda: place(home.files[0], "b0b") == 300)
    book, file = home.controller.screens.on(i).places, home.files[0]
    book.claim(file, "player:other:1:b0b")               # he watches on elsewhere
    history.record(file, 900, 1300, who="b0b")
    lap.client.request_media = lambda path, **k: {"ok": False, "error": "no"}
    ann = home.client("main")
    ann.command("cast", path=home.files[1], index=i, take_over=True)
    until(lambda: (ann.status()["playback_request"] or {}).get("state") == "failed")
    assert book.owner(file, "b0b") == "player:other:1:b0b"
    lap.client.command("transport", action="stop")
    time.sleep(0.4)
    assert place(file, "b0b") == 900


def test_a_tv_doesnt_forget_what_vlc_stopped_at(episodes):       # noqa: F811
    config.CFG["targets"] = [dict(DEN, people="b0b"), dict(VLC), dict(BED)]
    s = Server()
    s.play(1, episodes[0], who="main")
    s.server_vlc.plays(episodes[0], 300)
    s.poll()
    s.do("transport", action="stop")
    s.poll()
    s.play(0, episodes[1], who="b0b")
    s.tv(0).plays(episodes[1], 50)
    s.poll()
    assert s.screens.on(1).places.stopped["pos"] == 300


# ── opening and stopping ───────────────────────────────────────────────────

def by_hand(vlc, file="/home/bob/own.mkv"):
    vlc.plays(file, 5)
    vlc.said.clear()


def test_turning_it_off_leaves_what_was_opened_by_hand():
    vlc = Player([])
    vlc.start = lambda *a, **k: "playing"
    link = link_with(vlc)
    assert link._do(PLAY)["ok"]
    by_hand(vlc)
    link.stop(withdraw=True)
    assert not vlc.said and vlc.says["state"] == "PLAYING"


def test_turned_off_during_the_last_look_nothing_opens():
    vlc, box, looks = Player([]), {}, []
    status = vlc.status

    def look():
        looks.append(1)
        if len(looks) == 2:
            box["thread"] = threading.Thread(target=box["link"].stop)
            box["thread"].start()
            until(box["link"]._ended.is_set)
        return status()
    vlc.status = look
    box["link"] = link_with(vlc)
    assert box["link"]._do(PLAY)["ok"] is False
    box["thread"].join(5)
    assert not [s for s in vlc.said if s[0] == "start"]


def test_turned_off_while_vlc_opens_it_doesnt_play_on(monkeypatch):
    from vizgui import computer_link
    monkeypatch.setattr(computer_link, "CLOSE_S", 0.05)
    vlc, box = Player([]), {}
    start = vlc.start

    def slow(*args, **options):
        box["link"].stop()                       # it takes long: closing doesn't wait for it
        return start(*args, **options)
    vlc.start = slow
    box["link"] = link_with(vlc)
    assert box["link"]._do(PLAY)["ok"] is False and vlc.said[-1] == ("stop",)


def test_stop_is_for_the_one_thats_opening_not_the_one_before():
    vlc = Player([])
    link = link_with(vlc)
    assert link._do(PLAY)["ok"] and link._status({})["idle"] is False
    vlc.start = lambda *a, **k: "playing"        # the next one takes a moment
    link._client.request_media = lambda path: {"ok": True, "url": "/media/y"}
    assert link._do(dict(PLAY, path="/m/b.mkv"))["ok"]
    assert link._do({"do": "stop"})["ok"]
    vlc.plays(URL.replace("/x", "/y"), 0)
    vlc.said.clear()
    assert link._status({})["idle"] is True and ("stop",) in vlc.said


def test_stopped_while_its_being_fetched_vlc_never_opens(home):         # noqa: F811
    lap, i = ready(home)
    fetch, busy, go = lap.client.request_media, threading.Event(), threading.Event()

    def slow(path, **options):
        busy.set()
        go.wait(5)
        return fetch(path, **options)
    lap.client.request_media = slow
    lap.client.command("cast", path=home.files[0], index=i)
    assert busy.wait(5)
    lap.client.command("transport", action="stop")
    go.set()
    time.sleep(0.6)
    assert not starts(lap)
    lap.client.command("cast", path=home.files[1], index=i)      # and the next one does
    until(lambda: starts(lap))


# ── coming and going ───────────────────────────────────────────────────────

def test_a_computer_thats_back_later_is_followed_again(home):    # noqa: F811
    lap, i = ready(home)
    playing(home, lap, i, at=600)
    lap.client.command("target", index=0)
    lap.vlc.says["state"] = "PLAYING"                    # (it was paused when he left it)
    screens, device = home.controller.screens, config.CFG["targets"][i]["addr"]
    ask, away = lap.client.computer, threading.Event()
    away.set()

    def unreachable(*args, **what):
        if away.is_set():
            raise ServerConnectionError("no")
        return ask(*args, **what)
    lap.client.computer = unreachable

    def restart():
        from vizgui.places import Places
        computers.LINKS.leave(device)
        screens._engines.clear()
        screens._picked.clear()
        screens.places = Places()
        screens.start(home.controller._managed())
    home.controller.call(restart)
    engine = until(lambda: screens.on(i))
    time.sleep(0.4)
    assert not engine._now_path
    away.clear()
    lap.vlc.at(700)
    until(lambda: engine._now_path == home.files[0])


def test_a_late_goodbye_does_nothing_once_the_newer_app_left(home):      # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    old = lap.link._session
    again = home.laptop(c=lap.client)
    until(lambda: again.told and again.told[0][0] == "on")
    again.link.stop()
    lap.client.computer("withdraw", old, 5)
    assert sorted(access.people(config.CFG["targets"][i])) == ["b0b", "main"]


@pytest.mark.parametrize("refused", [True, False])
def test_a_screen_that_cant_be_picked_leaves_vlc_here_picked(refused):
    b, controller, local = backend()
    here = b._local_index()
    b.command("target", index=here)
    assert b.status["target_index"] == here
    b.command("target", index=1)
    assert b.status["target_index"] == 1
    if refused:
        controller.refused.emit({"reason": "no_screen"})
    else:
        controller.error.emit("It isn't there now")
    assert b.status["target_index"] == here and b._local_on
    b.command("target", index=1)                 # and one that can be picked is
    controller.status_changed.emit(dict(SERVER, target_index=1))
    controller.error.emit("something else")
    assert b.status["target_index"] == 1
