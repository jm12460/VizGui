"""Telling our own stream on the TV from another device's.

Scrubbing a converted video restarts its stream, so the TV's content changes
although it's still ours. On Windows, where a stream's program can't be looked
up, that was taken for another device: the episode was let go of, its next one
never came, and the window said nothing was playing while the TV played on."""
import logging
from unittest import mock

import pytest

from vizgui import engine as E
from vizgui.playback import targets as T
from vizgui.qmlbridge.playback import describe

OLD = "http://192.0.2.9:4000/?media_file=pipe_output"
NEW = "http://192.0.2.9:4111/?media_file=pipe_output"
THEIRS = "http://192.0.2.77:9000/?media_file=film.mp4"


class Tv:
    """A CastTarget whose TV plays whatever ``plays`` says."""
    name = "Cast"
    capabilities = T.CastTarget.capabilities
    not_ours = T.CastTarget.not_ours
    lost_to = T.CastTarget.lost_to
    owns_buffering_content = T.CastTarget.owns_buffering_content

    def __init__(self, ours=None):
        self.ours, self.plays, self.starts = ours, OLD, []
        self._fallback_host = "192.0.2.9"
        self.handle = mock.Mock(poll=lambda: None, pid=1)

    def available(self):
        return True, ""

    def start(self, path, items, auto_next, resume, audio, sub):
        self.starts.append((path, resume))
        return "playing"

    def sender_matches_content(self, content):
        if "192.0.2.9:" not in content:
            return False
        return self.ours if self.ours is None else content == self.plays

    def needs_advance_on_end(self):
        return True

    def shutdown(self):
        pass

    def status(self):
        if self.plays is None:
            return {"idle": True, "busy": False}
        film = self.plays == THEIRS
        return {"idle": False, "state": "PLAYING", "pos": 5, "dur": 6000 if film else 0,
                "file": "film.mp4" if film else "pipe_output", "live": not film,
                "content_id": self.plays}


@pytest.fixture(params=[None, True], ids=["owner unknown (Windows)", "owner known (Linux)"])
def playing(request, monkeypatch):
    """An engine playing a converted episode on the TV; its work waits in ``jobs``."""
    for name in ("record", "set_current", "clear_current", "clear_interrupted", "mark_finished"):
        monkeypatch.setattr(E.history, name, mock.Mock())
    monkeypatch.setattr(E.history, "capture_interrupted", lambda *_, **__: None)
    monkeypatch.setattr(E.probe, "probe", lambda _: {"audio": [], "subs": [], "chapters": [],
                                                    "duration": 180})
    monkeypatch.setattr(E.media, "folder_queue", lambda path: [path])
    monkeypatch.setattr(E.media, "next_file", lambda path: "/m/e4.mkv")
    monkeypatch.setattr(E.config, "CFG", {"auto_next": True, "targets": [
        {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}]})
    jobs, said = [], []
    e = E.Engine(run_async=lambda fn, done=None: jobs.append((fn, done)), on_status=said.append)
    tv = Tv(request.param)
    e.targets, e.active, e.target, e.target_index = {"cast": tv}, tv, "cast", 0

    def finish(n=0):
        fn, done = jobs.pop(n)
        result = fn()
        if done:
            done(result)

    def settle():
        while jobs:
            finish()
    e.finish, e.settle, e.said, e.screen = finish, settle, said, tv
    e.cast("/m/e3.mkv")
    settle()
    assert e.web_status()["playback_request"]["state"] == "playing"
    return e


def poll(e):
    e.poll_cast()
    e.settle()


def kept(e):
    return e._now_path == "/m/e3.mkv" and not e.other_sender_plays() and not e.said


def test_asking_the_tv_during_a_restart(playing):
    """What it still says then is the old stream: not to be remembered as ours."""
    e = playing
    e.jump_to(156)
    e.poll_cast(routine=True)
    e.finish(-1)                               # that answer comes before the start is done
    assert kept(e) and e.playback_position() == 156
    e.screen.plays = NEW
    e.settle()
    poll(e)
    assert kept(e) and e._receiver_content_id == NEW
    assert e.web_status()["playback_request"]["state"] == "playing"


def test_the_first_answer_after_a_restart_is_the_old_stream(playing):
    e = playing
    e.jump_to(156)
    e.screen.ours = None                           # it still says so, whoever it asks
    e.settle()                                 # started, and the TV still names the old one
    assert e.web_status()["playback_request"]["state"] == "starting"     # not confirmed by that
    assert e._receiver_content_id is None and e.playback_position() == 156
    e.screen.plays = NEW
    poll(e)
    poll(e)
    assert kept(e) and e._receiver_content_id == NEW
    assert e.web_status()["playback_request"]["state"] == "playing"


def test_not_knowing_whose_stream_it_is_isnt_a_takeover(playing):
    e = playing
    e.screen.ours, e.screen.plays = None, NEW
    for _ in range(3):
        poll(e)
    assert kept(e) and e._receiver_content_id == NEW


def test_the_next_episode_still_follows_a_scrub(playing):
    e = playing
    e.jump_to(176)
    e.poll_cast(routine=True)
    e.finish(-1)
    e.screen.plays = NEW
    e.settle()
    poll(e)
    e.screen.plays = None
    e.poll_cast()
    e.finish()
    assert e._now_path == "/m/e4.mkv"


def test_another_device_takes_over_after_two_answers(playing, caplog):
    e = playing
    e.screen.plays = THEIRS
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        poll(e)
        assert kept(e)
        poll(e)
    assert e._now_path is None and "Another device" in e.said[-1]
    line = next(r.getMessage() for r in caplog.records if "took over" in r.getMessage())
    assert "192.0.2.77:9000 plays film.mp4" in line and "192.0.2.9:4000" in line
    assert "e3.mkv" in line
    E.history.record.reset_mock()
    poll(e)
    E.history.record.assert_not_called()       # their place is never saved as ours


def test_one_odd_answer_is_forgotten(playing):
    e = playing
    for plays in (THEIRS, OLD, THEIRS, OLD):
        e.screen.plays = plays
        poll(e)
        assert kept(e)


def test_the_window_says_another_device_is_using_the_tv(playing):
    e = playing
    e.screen.plays = THEIRS
    poll(e)
    poll(e)
    shown = describe(e.web_status())
    assert shown["nothingText"] == "Another device is using the TV"
    assert shown["statusText"] == "Another device is using Den TV (Cast)"
    assert not shown["hasMedia"] and not shown["playing"] and shown["showTitle"] == ""
    assert shown["duration"] == 0 and shown["positionText"] == ""        # nothing of theirs to seek
    e.screen.plays = None                          # they stopped
    poll(e)
    assert describe(e.web_status())["nothingText"] == "Nothing playing"


@pytest.mark.parametrize("listens,running,content,theirs", [
    (None, True, NEW, None),                   # this computer; the program can't be looked up
    (True, True, NEW, False),
    (False, True, NEW, True),                  # another program on this computer
    (None, False, NEW, None),
    (None, True, THEIRS, True),
    (None, False, THEIRS, True),               # ours has ended, and this isn't from here
    (None, True, "https://cdn.example/film.mp4", True),
    (None, True, "nonsense", None), (None, True, None, None)])
def test_whose_stream(monkeypatch, listens, running, content, theirs):
    cast = T.CastTarget()
    cast._fallback_host = "192.0.2.9"
    cast.handle = mock.Mock(poll=lambda: None if running else 0, pid=1)
    monkeypatch.setattr(T.platforms, "process_listens_on_port", lambda *_: listens)
    assert cast.not_ours(content) is theirs
