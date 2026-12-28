"""Something that can't be started: said once, and what plays isn't touched."""
from unittest import mock

import pytest
from test_engine import CFG, make_engine

from vizgui import engine as E
from vizgui.qmlbridge.playback import describe

EMPTY = "This file is empty. It may be damaged or still downloading."


@pytest.fixture
def plays(tmp_path):
    """The first of two episodes plays; the engine and both files."""
    files = [tmp_path / f"Show S01E0{n}.mp4" for n in (1, 2)]
    for f in files:
        f.write_bytes(b"x" * 100)
    e, _, said = make_engine(advance=True)
    e.auto_next = True
    with mock.patch.object(E.config, "CFG", dict(CFG)), \
         mock.patch.object(E.history, "set_current"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.probe, "probe", return_value={"audio": [], "subs": [], "chapters": []}), \
         mock.patch.object(E.media, "next_file", return_value=str(files[1])):
        assert e.cast(str(files[0]))
        e._saw_playing = e._np_playing = True
        e._np_pos, e._np_dur, e._np_state = 600, 1300, "PLAYING"
        e._playback_request["state"] = "playing"
        said.clear()
        yield e, files, said


def unavailable(e, why="AirPlay can't play this"):
    e.active._avail = (False, why)


def test_what_plays_stays_when_the_next_choice_cant_start(plays):
    e, files, said = plays
    request, turn = dict(e._playback_request), e._launch_generation
    unavailable(e)
    assert e.cast(str(files[1])) is False
    assert said == ["AirPlay can't play this"] and e._message == said[0]
    assert e._now_path == str(files[0]) and e.now_title == files[0].name
    assert e._playback_request == request and e._launch_generation == turn
    assert e._np_state == "PLAYING" and e.playback_position() == 600


def test_the_window_shows_what_plays_not_what_failed(plays):
    e, files, _ = plays
    unavailable(e)
    e.cast(str(files[1]))
    seen = describe(e.web_status())
    assert seen["statusTone"] == "ok" and "stopped" not in seen["statusText"]
    assert seen["filePath"] == str(files[0])


def test_with_nothing_playing_the_failure_stays_to_be_read():
    e, _, said = make_engine(avail=(False, "VLC isn't installed"))
    assert e.cast("/m/x.mkv") is False
    assert e._playback_request["state"] == "failed" and said == ["VLC isn't installed"]


@pytest.mark.parametrize("again", [{"_request_id": "same"}, {"_picked_up": True}])
def test_what_cant_be_sent_again_has_failed(plays, again):
    e, files, _ = plays
    if "_request_id" in again:
        again = {"_request_id": e._playback_request["id"]}
    unavailable(e, "go-chromecast is gone")
    assert e.cast(str(files[0]), 600, **again) is False
    assert (e._playback_request["state"], e._playback_request["error"]) == (
        "failed", "go-chromecast is gone")


def end(e):
    e._np_pos = 1299
    e._poll_done({"idle": True, "busy": False, "state": ""})


@pytest.mark.parametrize("why", ["empty", "refused"])
def test_an_episode_that_ended_is_over_when_the_next_cant_start(plays, why):
    e, files, said = plays
    if why == "empty":
        files[1].write_bytes(b"")
    else:
        unavailable(e, EMPTY)
    end(e)
    assert e._now_path is None and not e._np_playing
    assert e._message == f"Couldn't go on with {files[1].name}: {EMPTY}"
    before = len(said)
    for _ in range(3):
        end(e)
    assert said[before:].count(EMPTY) == 0 and said.count(EMPTY) == 1      # not at every poll
    seen = describe(e.web_status())
    assert seen["playing"] is False and seen["statusText"] == f"Playback stopped: {EMPTY}"
    assert seen["episodeLabel"] == "S1 E2" and e._playback_request["title"] == files[1].name


def test_a_jump_that_is_refused_leaves_the_clock_alone(plays):
    e, files, _ = plays
    e.now_live, e._np_state = True, "PLAYING"
    unavailable(e)
    e.jump_to(900)
    assert e._awaiting is None and e._now_path == str(files[0])
