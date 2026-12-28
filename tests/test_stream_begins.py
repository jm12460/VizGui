"""A converted video that starts partway in begins at a keyframe, before the
place asked for. VizGui counts from where it really begins, and its sound
begins there too (2026-12-27: it said 21:56 of 21:52 and played on, and after
each skip a few seconds were silent)."""
import shutil
import subprocess
from unittest import mock

import pytest

from test_engine import make_engine
from vizgui import engine as E
from vizgui import transcode
from vizgui.qmlbridge.playback import describe

EP = "/m/ep13.mkv"


def _playing(asked, began, length=1312):
    e, _, _ = make_engine()
    e._now_path, e.now_title, e.now_live = EP, "ep13.mkv", True
    e._np_state, e._media = "PLAYING", {"audio": [], "subs": [], "chapters": [], "duration": length}
    e._resume_base, e._awaiting = asked, [asked, None]
    e._stream_begins(EP, asked, began)
    return e


@pytest.fixture(autouse=True)
def _no_current():
    with mock.patch.object(E.history, "set_current") as current:
        yield current


def test_the_clock_counts_from_where_the_stream_begins(_no_current):
    e = _playing(1146, 1141.44)
    e._np_pos = 20
    e._settled()
    assert e.playback_position() == 1162                # not 1166
    assert e._awaiting is None
    e.target = "cast"
    e._stream_begins(EP, 1146, 1141.44)
    # What a restart counts from:
    assert _no_current.call_args.args == (EP, "ep13.mkv", 1142, "main", e.places.key)


@pytest.mark.parametrize("began", [None, mock.Mock()])
def test_without_that_it_counts_from_the_place_asked_for(began):
    e = _playing(1146, began)
    e._awaiting, e._np_pos = None, 20
    assert e.playback_position() == 1166


def test_the_shown_time_stops_at_the_end():
    e = _playing(1146, 1146)
    e._awaiting, e._np_pos = None, 170
    assert e.playback_position() == 1312
    with mock.patch.object(E.history, "record") as record:
        e.remember()
    assert record.call_args.args[1:3] == (1312, 1312)
    late = describe({"now": {"title": "a.mkv", "pos": 1316, "dur": 30, "state": "PLAYING",
                             "live": True, "source_dur": 1312}})
    assert (late["position"], late["progress"], late["positionText"]) == (1312, 1.0, "21:52")


def test_pressing_forward_twice_goes_on_a_minute():
    """The first press lands before the 30 s, so the second counts from what was asked."""
    e = _playing(630, 622.1)
    e._awaiting, e._np_pos = None, 1
    with mock.patch.object(e, "cast") as cast:
        e.transport(e.forward)
        assert cast.call_args.args == (EP, 660)
        e._np_pos = 40                                  # 663 by now
        e.transport(e.forward)
        assert cast.call_args.args == (EP, 693)
        e._np_pos = 1
        e.transport(e.rewind)
        assert cast.call_args.args == (EP, 594)         # 30 s before what's on


# ── what ffmpeg does ───────────────────────────────────────────────────────

def test_packet_times():
    out = ("#software: x\n#tb 0: 1/1000\n#tb 1: 1/48000\n"
           "0, 1141430, 1141515, 41, 5000, 0x1\n1, 54789120, 54789120, 1024, 300, 0x2\n")
    assert transcode._packet_times(out) == [1141.515, 1141.44]
    avi = "#tb 0: 1/25\n0, 670, -9223372036854775808, 1, 5000, 0x1\n"
    assert transcode._packet_times(avi) == [26.8]


@pytest.mark.parametrize("run", [{"side_effect": subprocess.TimeoutExpired("ffmpeg", 5)},
                                 {"side_effect": OSError("gone")},
                                 {"return_value": mock.Mock(stdout="")},
                                 {"return_value": mock.Mock(stdout="0, what\n")}])
def test_if_ffmpeg_cant_say_it_counts_from_the_place_asked_for(run):
    with mock.patch.object(transcode.subprocess, "run", **run):
        assert transcode.stream_began("/m/a.mkv", 600) == 600
    assert transcode.stream_began("/m/a.mkv", 0) == 0


def _first(path, stream):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries",
                          "packet=pts_time", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, timeout=30).stdout.split()
    return min(float(t.strip(",")) for t in out)


@pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
def test_a_real_stream_begins_at_the_keyframe_with_its_sound(tmp_path):
    source, stream = tmp_path / "a b's.mkv", tmp_path / "out.mp4"
    made = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=64x64:r=10:d=30", "-f", "lavfi",
         "-i", "sine=440:d=30", "-c:v", "libx264", "-g", "80", "-keyint_min", "80",
         "-sc_threshold", "0", "-c:a", "aac", str(source)], capture_output=True, timeout=60)
    if made.returncode:
        pytest.skip("this ffmpeg has no libx264")
    assert transcode.stream_began(str(source), 22) == pytest.approx(16, abs=0.3)
    with open(stream, "wb") as out:
        subprocess.run(transcode.ffmpeg_command(str(source), copy_video=True, start=22),
                       stdout=out, check=True, timeout=60)
    assert _first(stream, "v:0") == pytest.approx(0, abs=0.4)
    assert sorted(float(t.strip(",")) for t in subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "packet=pts_time",
         "-of", "csv=p=0", str(stream)], capture_output=True, text=True).stdout.split())[2] < 0.5
