"""Buttons pressed while something is still starting, a restart while it's
watched elsewhere, and this computer's VLC used by hand: found by the simulated
house (house_rules.py). Fake players; no real TV, VLC or network."""
import os

import pytest

from vizgui import config, history
from vizgui.screens import Screens
from test_changed_meanwhile import Alone
from test_local_vlc import SERVER, backend, playing, qapp, stepped  # noqa: F401
from test_screens import DEN, BED, VLC, Server, episodes, place  # noqa: F401


class Slow:
    """Mixed into a server: its TVs take what they're given, and play later."""
    def starts(self, i, path, pos=0, live=False):
        self.do("target", index=i)
        tv = self.tv(i)
        tv.seek = lambda by: tv.said.append((tv.device.get("name"), "seek", by))
        plays, tv.live = tv.plays, live
        tv.plays = lambda *a, **k: tv.says.update(idle=True, busy=True)
        answer = self.do("cast", path=path, resume=pos)
        tv.plays = plays
        return tv, answer

    def tv(self, i):
        return self.screens.on(i).targets["cast"]


class Den(Slow, Server):
    pass


@pytest.fixture
def den(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, VLC]
    return Den()


def asked(s, *what):
    """What the players were told, of these."""
    return [w[1:] for w in s.said if w[1] in what]


def test_a_skip_waits_until_it_plays(den, episodes):  # noqa: F811
    tv, _ = den.starts(0, episodes[0], 188)
    den.do("transport", action="forward")
    den.do("transport", action="forward")
    assert den.status()["now"]["pos"] == 248 and not asked(den, "seek_to")
    tv.plays(episodes[0], 189)
    den.poll()
    assert asked(den, "seek_to") == [("seek_to", 248)]
    den.poll()
    assert asked(den, "seek_to") == [("seek_to", 248)] and den.status()["now"]["pos"] == 248


def test_a_jump_does_too_and_the_last_one_counts(den, episodes):  # noqa: F811
    tv, _ = den.starts(0, episodes[0], 500)
    den.do("jump", secs=900)
    den.do("jump", secs=100)
    assert den.status()["now"]["pos"] == 100
    tv.plays(episodes[0], 500)
    den.poll()
    assert asked(den, "seek_to") == [("seek_to", 100)]


@pytest.mark.parametrize("press", [dict(kind="jump", secs=264), dict(kind="transport", action="forward")])
def test_a_converted_video_starts_again_from_there(den, episodes, press):  # noqa: F811
    den.starts(0, episodes[0], 702, live=True)
    den.do(**press)
    to = press.get("secs", 732)
    assert asked(den, "start", "seek_to") == [("start", os.path.basename(episodes[0]), at) for at in (702, to)]


def test_a_skip_isnt_for_what_was_started_since(den, episodes):  # noqa: F811
    den.starts(0, episodes[0])
    den.do("transport", action="forward")
    tv, _ = den.starts(0, episodes[1])
    tv.plays(episodes[1], 1)
    den.poll()
    assert not asked(den, "seek_to")


def test_stop_forgets_it(den, episodes):  # noqa: F811
    den.starts(0, episodes[0])
    den.do("transport", action="forward")
    den.do("transport", action="stop")
    assert den.screens.on(0)._skip_to is None


def test_play_pressed_twice_starts_it_once(den, episodes):  # noqa: F811
    _, first = den.starts(0, episodes[0])
    again = den.do("cast", path=episodes[0], resume=0)
    assert again["ok"] and again["request_id"] == first["request_id"]
    assert len(asked(den, "start")) == 1


@pytest.mark.parametrize("change", ["place", "file", "later", "skipped"])
def test_but_another_play_counts(den, episodes, change, monkeypatch):  # noqa: F811
    den.starts(0, episodes[0])
    if change == "later":
        den.screens.on(0)._request_started_at -= 9
    if change == "skipped":
        den.do("jump", secs=300)
    den.do("cast", path=episodes[change == "file"], resume=60 if change == "place" else 0)
    assert len(asked(den, "start")) == 2


def test_the_app_without_a_server_waits_too(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, VLC]

    class App(Slow, Alone):
        tv = lambda self, i: self.cast                   # noqa: E731
    s = App()
    tv, _ = s.starts(0, episodes[0], 188)
    s.do("transport", action="forward")
    tv.plays(episodes[0], 189)
    s.poll()
    assert asked(s, "seek_to") == [("seek_to", 218)]


def test_after_a_restart_a_tv_thats_behind_doesnt_take_the_place(den, episodes, monkeypatch):  # noqa: F811
    """Watched to its end on one TV, and playing on at 819 on another."""
    den.play(1, episodes[0]); den.tv(1).plays(episodes[0], 700); den.poll()
    den.play(0, episodes[0]); den.tv(0).plays(episodes[0], 1290); den.poll()
    den.tv(0).says = {"idle": True, "busy": False}; den.poll(); den.poll()
    den.play(0, episodes[2]); den.tv(0).plays(episodes[2], 60); den.poll()
    assert history.load()[episodes[0]]["finished"]
    plays = {i: dict(den.tv(i).says) for i in (0, 1)}
    den.screens.shutdown()
    again = Den.__new__(Den)
    again.said, again.jobs, again.now, again.server_vlc = [], {}, 0.0, den.server_vlc
    again.screens = Screens(again._engine, clock=lambda: 0.0)
    again.screens.start([0, 1, 2])
    for i, says in plays.items():
        again.tv(i).says = says
    again.settle(); again.poll()
    again.tv(1).plays(episodes[0], 830)
    again.tv(1).says["content_id"] += "?again"           # the stream as it was sent again
    e = again.screens.on(1)
    e._last_save = 0
    again.poll()
    assert e.playback_position() == 830 and history.load()[episodes[0]]["finished"]


# ── this computer's own VLC, used by hand ─────────────────────────────────

def left_at(pos):
    p, client, vlc, steps, _ = stepped()
    p.play("/media/e01.mkv")
    steps.drain(); playing(vlc, "e01.mkv", pos); p.poll(); steps.drain()
    p.leave(); steps.drain()
    playing(vlc, "e01.mkv", pos, state="PAUSED")
    vlc.calls.clear()
    return p, client, vlc, steps


@pytest.mark.parametrize("state,pos,at,paused", [
    ("PAUSED", 40, 40, False),               # as it was left
    ("PLAYING", 99, 99, True),               # Play pressed in VLC itself: on from there
    ("PAUSED", 99, 99, False)])              # ... and paused again
def test_continue_here_goes_on_from_where_vlc_is_by_now(state, pos, at, paused):
    p, _, vlc, steps = left_at(40)
    playing(vlc, "e01.mkv", pos, state=state)
    went = []
    p.hand_over("/media/e01.mkv", 40, went.append)
    steps.drain()
    assert went == [at] and bool([c for c in vlc.calls if "pause" in str(c)]) is paused


def test_continue_here_with_something_else_or_nothing_in_vlc():
    p, _, vlc, steps = left_at(40)
    went = []
    p.hand_over("/media/e02.mkv", 7, went.append)
    vlc.state = {"idle": True, "busy": False, "closed": True}
    p.hand_over("/media/e01.mkv", 40, went.append)
    steps.drain()
    assert went == [7, 40] and not vlc.calls


def test_picked_again_what_it_plays_by_hand_is_followed():
    p, client, vlc, steps = left_at(40)
    playing(vlc, "e01.mkv", 99)
    client.arrived = {"ok": True, "last": {"path": "/media/e07.mkv", "there": False}}
    answers, client.command = client.command, lambda kind, **k: (
        client.arrived if kind == "arrive" else answers(kind, **k))
    p.enter(); steps.drain(); p.poll(); steps.drain()
    assert p.path == "/media/e01.mkv" and p.now["pos"] == 99 and p.now["state"] == "PLAYING"
    p.leave(); steps.drain()
    playing(vlc, "e01.mkv", 120, state="PAUSED")         # paused as we left: that's an old one
    p.enter(); steps.drain()
    assert p.path is None and "stop" in vlc.calls
