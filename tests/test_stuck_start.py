"""A TV that takes a stream but never starts it is stopped and sent it once
more (2026-12-27: subtitles turned on, then a black screen for minutes). The
simulated house's TVs, and a fake target for the details; no real TV."""
import json
from types import SimpleNamespace
from unittest import mock

import pytest

from test_house_findings import LAPTOP, PHONE, A1, A3, C1, C2, house   # noqa: F401 - fixture
from test_phone_handoff import at, page
from test_playback_requests import launch                           # noqa: F401 - fixture
from test_virtual_house import houses, qapp                         # noqa: F401 - fixtures
from vizgui import engine
from vizgui.playback import targets
from vizgui.qmlbridge.playback import describe

OURS, THEIRS = "http://192.0.2.9:4000/?media_file=x", "http://192.0.2.77:9000/film"
OURS_AGAIN = OURS.replace("4000", "4001")      # each go-chromecast has a port of its own


def launches(h, tv):
    return sum(f"{tv.name}: launching" in line for line in h.trace)


# ── in the house ──────────────────────────────────────────────────────────

@pytest.fixture
def stuck(house):                              # noqa: F811
    """A1 played for a while, then was jumped in: its new stream gets stuck."""
    h = house
    h.go(("play", PHONE, A1, True), 45)
    h.stuck = 1.0
    h.go(("jump", PHONE, 0.5), 15)
    assert h.den.state == "BUFFERING" and launches(h, h.den) == 2
    return h


def test_it_goes_on_from_the_same_place(stuck):
    h, half = stuck, stuck.lengths[stuck.files[A1]] // 2
    h.stuck = 0.0
    h.go(60)
    assert h.den.state == "PLAYING" and h.den.path == h.files[A1]
    assert half < h.den.pos < half + 60 and launches(h, h.den) == 3
    now = h.laptop.status["now"]
    assert now["path"] == h.files[A1] and abs(now["pos"] - h.den.pos) < 5
    assert h.place(A1) > half and not h.broken


def test_it_is_only_tried_once_more_and_then_said(stuck):
    h = stuck
    h.go(200)
    request = h.laptop.status["playback_request"]
    assert request["state"] == "failed" and request["error"] == engine.Engine.TV_STUCK
    assert launches(h, h.den) == 3
    h.stuck = 0.0
    h.go(("play", LAPTOP, A1, False), 40)      # and playing it again is a fresh start
    assert h.den.state == "PLAYING" and h.den.pos > h.lengths[h.files[A1]] // 2


def test_an_episode_that_never_played_keeps_its_place(house):      # noqa: F811
    """Found by the house (6036): the next episode, watched before, got stuck
    as it came up by itself, and sending it again put its place back to 0."""
    h = house
    h.left_at(C2, h.lengths[h.files[C2]])
    h.go(("play", PHONE, C1, True), 20, ("jump", PHONE, 0.835), 12)
    h.stuck = 1.0
    h.go(55)
    assert any("gets stuck" in line for line in h.trace)
    before, tries = h.saved(h.files[C2]), launches(h, h.den)
    h.go(35)
    assert launches(h, h.den) == tries + 1 and before["finished"]
    assert h.saved(h.files[C2]) == before


@pytest.mark.parametrize("instead", [("button", LAPTOP, "stop"), ("play", LAPTOP, A3, True),
                                     ("someone_else_casts", 0)])
def test_whatever_was_done_meanwhile_stands(stuck, instead):
    h = stuck
    h.stuck = 0.0
    h.go(instead, 90)
    assert launches(h, h.den) == (3 if instead[0] == "play" else 2)
    assert h.den.path != h.files[A1] and not h.broken


# ── the details ───────────────────────────────────────────────────────────

class Cast:
    name, start_patience = "Fake Cast", targets.PATIENCE_S

    def __init__(self, clock):
        self.clock, self.calls, self.answer = clock, [], "playing"

    def available(self):
        return True, ""

    def start_guarded(self, path, items, auto_next, resume, audio, sub, *, current, **options):
        self.calls.append((resume, audio, sub, options))
        self._caster_launched_at = self.clock[0]
        return self.answer

    def status(self):
        return {"idle": True, "busy": True}

    def sender_matches_content(self, content):
        return {OURS: True, OURS_AGAIN: True, THEIRS: False}.get(content)


@pytest.fixture
def start(launch, monkeypatch):                # noqa: F811
    e, path, pending, messages = launch
    clock = [100.0]
    monkeypatch.setattr(engine.time, "monotonic", lambda: clock[0])
    e.active = e.targets["cast"] = Cast(clock)
    lab = SimpleNamespace(e=e, tv=e.active, messages=messages,
                          request=lambda: e.web_status()["playback_request"])

    def launched():
        fn, done = pending.pop(0)
        done(fn())
        pending.clear()

    def wait(seconds, **status):
        for _ in range(int(seconds // 2)):
            clock[0] += 2
            e._poll_done({"idle": False, "pos": 0, "dur": 0, **status})
            e.tick()
    lab.launched, lab.wait = launched, wait
    e.cast(path, 138, audio=1, sub={"i": 2})
    launched()
    return lab


BUFFERS = {"state": "BUFFERING", "file": "pipe_output", "content_id": OURS}
NOTHING = {"idle": True, "busy": True}


@pytest.mark.parametrize("shows", [BUFFERS, NOTHING], ids=["buffering", "nothing"])
def test_the_same_is_sent_again_after_a_rest(start, shows):
    first = start.request()["id"]
    start.wait(24, **shows)
    assert len(start.tv.calls) == 1 and "restarted" not in start.request()
    start.wait(4, **shows)
    start.launched()
    assert [c[:3] for c in start.tv.calls] == [(138, 1, {"i": 2})] * 2
    assert start.tv.calls[1][3] == {"rest": engine.Engine.STUCK_REST_S}
    assert start.request()["id"] == first and start.request()["state"] == "starting"
    assert describe(start.e.web_status())["statusText"] == "The TV got stuck. Trying once more…"
    start.wait(10, **dict(BUFFERS, content_id=OURS_AGAIN))
    start.wait(2, **dict(BUFFERS, content_id=OURS_AGAIN, state="PLAYING"))
    assert start.request()["state"] == "playing" and len(start.tv.calls) == 2


@pytest.mark.parametrize("shows", [
    dict(BUFFERS, content_id=THEIRS),          # someone else's video
    dict(BUFFERS, content_id=None),            # whose isn't known
    dict(BUFFERS, state="PAUSED"),             # paused before it got to play
    {"idle": True, "busy": False},             # our program ended: not stuck
    {"idle": True, "busy": True, "error": "i/o timeout"},       # off the network
], ids=["theirs", "unknown", "paused", "ended", "unreachable"])
def test_nothing_else_is_taken_for_a_stuck_start(start, shows):
    start.wait(20, **BUFFERS)
    start.wait(20, **shows)
    assert len(start.tv.calls) == 1 and start.e._attempt_number == 1


def test_a_computer_without_a_hardware_encoder_gets_longer(start):
    start.tv.start_patience = targets.PATIENCE_CPU_S
    start.wait(36, **BUFFERS)
    assert start.e._attempt_number == 1
    start.wait(6, **BUFFERS)
    assert start.e._attempt_number == 2


def test_a_second_try_that_fails_blames_the_tv_not_the_file(start):
    start.tv.answer = targets.LAUNCH_FAILED
    start.wait(28, **BUFFERS)
    start.launched()
    assert start.request()["state"] == "failed"
    assert start.request()["error"] == engine.Engine.TV_STUCK == start.messages[-1]


def test_the_tv_is_left_alone_for_the_rest(monkeypatch):
    clock, slept, asked = [0.0], [], []
    monkeypatch.setattr(targets.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(targets.time, "sleep",
                        lambda s: (slept.append(s), clock.__setitem__(0, clock[0] + s)))
    profile = targets.media.MediaFormatProfile(video_codec="h264")
    with mock.patch.object(targets, "gc", side_effect=lambda *a, **k: asked.append((a[0], clock[0]))
                           or (True, "Idle")), \
         mock.patch.object(targets.media, "probe_media", return_value=profile), \
         mock.patch.object(targets.media, "symlink_serve", side_effect=lambda p, folder: p), \
         mock.patch.object(targets.platforms, "launch_caster", side_effect=lambda *a, **k: (
             asked.append(("launch", clock[0])), mock.Mock(poll=lambda: 1, pid=1, returncode=1))[1]):
        t = targets.CastTarget()
        t.start("/m/x.mp4", ["/m/x.mp4"], False, rest=5)
        times = dict(reversed(asked))
        assert 5 <= times["launch"] - times["stop"] < 7 and t.start_patience == targets.PATIENCE_S
        asked.clear()                          # something else was picked meanwhile
        wanted = iter([True, True, True, False, False, False])
        assert "superseded" in t.start("/m/x.mp4", ["/m/x.mp4"], False, rest=5,
                                       current=lambda: next(wanted))["error"]
        assert "launch" not in dict(asked)


def test_the_phone_says_so_too():
    tries = at(1, "Show A - S01E01 - Pilot.mkv", request="starting")
    tries["playback_request"]["restarted"] = True
    page(f"""
await step({json.dumps(tries)});
assert.equal(h.$('time').textContent,'The TV got stuck. Trying once more…');
""")
