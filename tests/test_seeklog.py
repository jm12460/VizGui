"""The log says what was sought, where the player ended up, and when VLC goes
on to the next file by itself."""
import logging
import os
from unittest import mock

from vizgui import engine as E
from vizgui.seeklog import SeekLog

from test_engine import FakeTarget
from test_local_vlc import player


def lines(caplog, text):
    return [r.getMessage() for r in caplog.records if text in r.getMessage()]


class Vlc(FakeTarget):
    def __init__(self):
        super().__init__()
        self.pos = 30
        self.path = "/m/e1.mkv"

    def seek(self, secs):
        self.pos += secs

    def seek_to(self, secs):
        self.pos = secs

    def supports(self, _feature):
        return True

    def status(self):
        return {"idle": False, "state": "PLAYING", "pos": self.pos, "dur": 180,
                "file": os.path.basename(self.path), "path": self.path}


def engine(clock):
    e = E.Engine(run_async=E.run_sync, on_change=lambda: None, on_status=lambda _: None)
    vlc = Vlc()
    e.targets = {"cast": FakeTarget(), "vlc": vlc}
    e.active, e.target = vlc, "vlc"
    e._seeks = SeekLog(clock=lambda: clock[0])
    e._now_path = vlc.path
    e.poll_cast()
    return e, vlc


def test_quick_skips_are_logged_with_where_they_ended(caplog):
    clock = [100.0]
    e, _ = engine(clock)
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        e.transport(e.forward)
        clock[0] += 0.2
        e.transport(e.forward)
        assert not lines(caplog, "now, from")            # VLC may still say the old place
        clock[0] += 2
        e.poll_cast()
        e.poll_cast()
    assert len(lines(caplog, "skip ahead 30s asked at")) == 2
    done = lines(caplog, "now, from")
    assert len(done) == 1 and "at 90s now, from 30s, after 2 seeks" in done[0]


def test_a_lost_skip_shows(caplog):
    clock = [100.0]
    e, vlc = engine(clock)
    vlc.seek = lambda secs: None
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        e.transport(e.rewind)
        clock[0] += 2
        e.poll_cast()
    assert "at 30s now, from 30s, after 1 seek" in lines(caplog, "now, from")[0]


def test_seeking_to_a_place_is_logged(caplog):
    clock = [100.0]
    e, _ = engine(clock)
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        e.jump_to(120)
        clock[0] += 2
        e.poll_cast()
    assert lines(caplog, "seek to 120s asked at 30s")
    assert "at 120s now, from 30s" in lines(caplog, "now, from")[0]


def test_vlc_going_on_by_itself_is_logged_once(caplog):
    clock = [100.0]
    e, vlc = engine(clock)
    vlc.pos = 178
    e.poll_cast()
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        e.transport(e.forward)
        vlc.path, vlc.pos = "/m/e2.mkv", 1
        clock[0] += 2
        with mock.patch.object(E.probe, "probe", return_value=None):
            e.poll_cast()
            e.poll_cast()
    moved = lines(caplog, "moved on from")
    assert len(moved) == 1 and "e1.mkv" in moved[0] and moved[0].endswith("to e2.mkv")
    assert not lines(caplog, "now, from")                # that seek was in the last file


def test_another_screens_place_is_not_where_a_seek_ended(caplog):
    clock = [100.0]
    seeks = SeekLog(clock=lambda: clock[0])
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        seeks.asked("VLC", "skip ahead 30s", 30)
        clock[0] += 5
        seeks.reported("Den TV", "PLAYING", 700)
        seeks.reported("VLC", "PLAYING", 60)
    assert not lines(caplog, "now, from")


def test_vlc_on_this_pc_logs_its_skips_too(caplog):
    p, _, vlc, now = player()
    p.play("/media/e01.mkv")
    vlc.state = {"idle": False, "state": "PLAYING", "pos": 30, "dur": 1300}
    p.poll()
    with caplog.at_level(logging.INFO, logger="viz-gui"):
        p.transport("forward")
        p.transport("forward")
        vlc.state["pos"] = 90
        now[0] += 2
        p.poll()
        p.seek_to(300)
        p.play("/media/e02.mkv")                          # a new file: that seek is forgotten
        now[0] += 2
        p.poll()
    done = lines(caplog, "now, from")
    assert len(done) == 1 and "at 90s now, from 30s, after 2 seeks" in done[0]
