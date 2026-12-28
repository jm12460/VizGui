"""Places that used to get lost: a start that never played, a skip while VLC
was still opening, Play in VLC's own window after a stop, and a computer that
was offline when its video ended. Also: subtitles off in the server's VLC, and
Stop while VLC opens. Fake players; no real VLC or TV."""
import pytest

from vizgui import engine as E, history
from vizgui.server_client import ServerConnectionError, ServerRefused
from test_local_vlc import FakeVlc, Steps, player, sync
from test_stop_and_next import EP, NEXT, OPENING, at, local, qapp, starts, tv  # noqa: F401

STOPPED = {"idle": True, "busy": False}


class ServerVlc(FakeVlc):
    name = "VLC"

    def __init__(self):
        super().__init__()
        self.subs = []

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.subs.append(sub)
        return super().start(path, items, auto_next, resume, audio, sub)

    def available(self):
        return True, ""

    def needs_advance_on_end(self):
        return False

    def native_skip(self):
        return True

    def shutdown(self):
        pass


@pytest.fixture
def vlc(tv):  # noqa: F811 - the fixture
    """The engine from ``tv``, with the server's own VLC picked."""
    e, _, _ = tv
    v = e.targets["vlc"] = ServerVlc()
    e.set_target_index(1)

    def poll(*states):
        for state in states:
            v.state = dict(state, path=EP) if not state["idle"] else state
            e.poll_cast()
    return e, v, poll


def kept(path=EP):
    return history.resume_pos(path)


# ── a start that never played ─────────────────────────────────────────────

def test_from_the_start_but_it_never_played(tv):  # noqa: F811
    e, screen, poll = tv
    poll(at(300), at(400))
    e.transport(e.stop)
    poll(STOPPED)
    assert kept() == 400
    screen.state = OPENING
    e.cast(EP)                                   # from the start; the TV gets stuck on it
    poll(at(0, 1000, "BUFFERING"))
    e.cast(NEXT)
    assert kept() == 400


def test_from_the_start_and_it_played(tv):  # noqa: F811
    e, screen, poll = tv
    poll(at(300), at(400))
    e.cast(EP)
    poll(at(0, state="BUFFERING"), at(40), at(41))
    e.transport(e.stop)
    assert kept() == 41


# ── a skip while it's still on its way to its place ───────────────────────

@pytest.mark.parametrize("fn,to", [("rewind", 270), ("forward", 330)])
def test_a_skip_before_vlc_is_there(vlc, fn, to):
    e, v, poll = vlc
    history.record(EP, 300, 1000)
    v.state = OPENING
    e.cast(EP, 300)
    e.transport(getattr(e, fn))
    assert e.playback_position() == to
    poll(at(0))                                  # not there yet, and closed by hand
    poll(STOPPED)
    assert e.places.stopped["pos"] == to and kept() == 300
    e.transport(e.playpause)
    assert v.started[-1] == (EP, to)


def test_a_skip_once_its_there_counts(vlc):
    e, v, poll = vlc
    e.cast(EP, 300)
    e.transport(e.rewind)
    poll(at(271), at(275))
    assert e.playback_position() == 275
    e.remember()
    assert kept() == 275


# ── Play in VLC's own window, after a stop ────────────────────────────────

def stopped_at(vlc, pos=700, began=300):
    e, v, poll = vlc
    e.cast(EP, began)
    poll(at(began), at(pos))
    e.transport(e.stop)
    poll(STOPPED)
    assert kept() == pos and e.places.stopped["pos"] == pos
    v.calls.clear()


def test_play_in_vlc_itself_goes_on_where_it_was_stopped(vlc):
    e, v, poll = vlc
    stopped_at(vlc)
    poll(at(302))                                # VLC starts its item where it was first opened
    assert v.calls == [("seek_to", 700)] and e.playback_position() == 700 and kept() == 700
    poll(at(701), at(730))
    assert v.calls == [("seek_to", 700)] and e.playback_position() == 730


def test_play_in_vlc_itself_after_it_went_further_elsewhere(vlc):
    e, v, poll = vlc
    stopped_at(vlc)
    e.places.claim(EP, "player:laptop:1")
    history.record(EP, 850, 1000)
    poll(at(302))
    assert v.calls == [("seek_to", 850)] and kept() == 850


@pytest.mark.parametrize("state", [dict(at(702)), dict(at(302), state="PAUSED")])
def test_vlc_is_left_alone_when_it_is_there_or_paused(vlc, state):
    e, v, poll = vlc
    stopped_at(vlc)
    poll(state)
    assert v.calls == []


def test_something_else_opened_in_vlc_isnt_moved(vlc):
    e, v, _ = vlc
    stopped_at(vlc)
    v.state = dict(at(5), path=NEXT)
    e.poll_cast()
    assert v.calls == [] and e.playback_position() == 5


def test_after_the_end_it_starts_over(vlc):
    e, v, poll = vlc
    e.cast(EP, 300)
    poll(at(300), at(998), STOPPED)
    poll(at(302))
    assert v.calls == [("seek_to", 0)] and e.playback_position() == 0      # as VizGui's own Play does


# ── Stop while VLC is still being opened ──────────────────────────────────

def opened_during(vlc, pressed):
    """Play, and ``pressed()`` before VLC is there: in the desktop app work
    runs side by side, so what that sends can get to VLC first."""
    e, v, _ = vlc
    steps, real = Steps(), v.start
    e._run = steps

    def start(*args, **kwargs):
        v.start = real
        pressed()
        for job in steps.pending()[1:]:
            job.finish()
        v.calls.clear()                      # there was nothing yet
        return real(*args, **kwargs)
    v.start = start
    e.cast(EP)
    steps.drain()
    return v


def test_stop_while_vlc_opens(vlc):
    e = vlc[0]
    v = opened_during(vlc, lambda: e.transport(e.stop))
    assert [p for p, _ in v.started] == [EP] and v.calls == ["stop"]


def test_a_new_start_after_that_stop_isnt_stopped(vlc):
    e = vlc[0]
    v = opened_during(vlc, lambda: (e.transport(e.stop), e.cast(NEXT)))
    assert {p for p, _ in v.started} == {EP, NEXT} and "stop" not in v.calls


def test_a_computer_goes_on_itself_while_vlc_opens(vlc, monkeypatch):
    from vizgui.playback import targets
    monkeypatch.setattr(targets.time, "sleep", lambda s: None)
    e = vlc[0]
    e._started_by = ("laptop",)

    def arrive():
        e._started_by = ("laptop",)
        e._arrive({"player": "laptop"})
        vlc[1].state = {"idle": True, "busy": False, "closed": True}      # it isn't there yet
        e.poll_cast()
    v = opened_during(vlc, arrive)
    assert v.started == [(EP, 0)] and v.calls == ["pause_only"]


# ── subtitles off ─────────────────────────────────────────────────────────

def test_subtitles_off_in_the_servers_vlc(vlc):
    e, v, poll = vlc
    e.cast(EP)
    poll(at(50))
    e.select_sub(None)                           # VLC may be showing a default one
    assert v.subs == [None, False]
    poll(at(51))
    e.select_sub(None)
    assert len(v.subs) == 2                      # off already
    e.select_sub({"i": 0, "si": 0})
    poll(at(52))
    e.select_sub(None)
    assert v.subs[2:] == [{"i": 0, "si": 0}, False]


def test_off_stays_off_when_its_played_again(vlc):
    e, v, poll = vlc
    e.cast(EP)
    poll(at(50))
    e.select_sub(None)
    poll(at(60))
    e.transport(e.stop)
    poll(STOPPED)
    e.transport(e.playpause)
    assert v.subs[-1] is False


def test_a_tv_is_never_told_off(tv):  # noqa: F811
    e, screen, poll = tv
    got = []
    screen.start = lambda *a, sub=None, **k: got.append(sub) or "playing"
    e.cast(EP, 0, sub=False)                     # came from VLC, where that means something
    assert e._sub is None and got in ([None], [])
    poll(at(50))
    count = starts(screen)
    e.select_sub(None)
    assert starts(screen) == count


# ── a computer that was offline ───────────────────────────────────────────

def offline(client):
    """-> the function that connects it again"""
    real = client.command

    def gone(kind, **_):
        raise ServerConnectionError("Cannot communicate with VizGui")
    client.command = gone
    return lambda: setattr(client, "command", real)


def careful(fn, done=None):
    """As run_async: an exception is an answer."""
    try:
        result = fn()
    except Exception as exc:                     # noqa: BLE001
        result = {"error": str(exc)}
    if done:
        done(result)


def on_a_laptop():
    p, client, v, now = player()
    p._run = careful
    p.play(EP)
    v.state = at(100)
    p.poll()
    return p, client, v, now


def sent(client):
    return [c for k, c in client.commands if k == "progress"]


def test_the_last_place_is_sent_once_its_connected_again():
    p, client, v, now = on_a_laptop()
    back = offline(client)
    now[0] += 60
    v.state = at(160)
    p.poll()
    now[0] += 60
    v.state = at(220)
    p.poll()
    v.state = STOPPED
    p.poll()                                     # and VLC is closed
    assert p._again.isActive()
    p._send_again()                              # still offline
    before = len(sent(client))
    back()
    now[0] += 30
    p._send_again()
    late = sent(client)[before:]
    assert [(c["path"], c["pos"], c["playing"], c["late"]) for c in late] == [(EP, 220, False, 30)]
    p._send_again()
    assert len(sent(client)) == before + 1 and not p._again.isActive()


def test_a_newer_place_that_arrives_replaces_the_one_that_didnt():
    p, client, v, now = on_a_laptop()
    back = offline(client)
    now[0] += 60
    v.state = at(160)
    p.poll()
    back()
    now[0] += 60
    v.state = at(220)
    p.poll()
    count = len(sent(client))
    p._send_again()
    assert sent(client)[-1]["pos"] == 220 and len(sent(client)) == count and not p._unsent


def test_a_place_the_server_refuses_isnt_sent_again():
    p, client, v, now = on_a_laptop()

    def no(kind, **_):
        raise ServerRefused("File is not available")
    client.command = no
    now[0] += 60
    p.poll()
    assert not p._unsent and not p._again.isActive()


def test_it_isnt_tried_forever():
    from vizgui.qmlbridge import localplay
    p, client, v, now = on_a_laptop()
    offline(client)
    now[0] += 60
    p.poll()
    assert p._unsent
    now[0] += localplay.KEEP_UNSENT_S + 1
    p._send_again()
    assert not p._unsent and not p._again.isActive()


def tell(e, monkeypatch, pos, player="laptop", session=1, seq=1, **more):
    from vizgui import engine_phone
    monkeypatch.setattr(engine_phone, "web_path_ok", lambda p: True)
    return e._remote_player("progress", dict(path=EP, pos=pos, dur=1000, title="e01.mkv", playing=True,
                                              player=player, session=session, seq=seq, **more))


def test_the_server_saves_a_late_place(tv, monkeypatch):  # noqa: F811
    e, *_ = tv
    tell(e, monkeypatch, 200)
    e._remote_player("progress", dict(path=NEXT, pos=30, dur=1000, player="laptop", session=2, seq=9))
    assert tell(e, monkeypatch, 640, seq=5, late=40) == {"ok": True}    # (older than what it said of NEXT)
    assert kept() == 640
    assert not any(r["path"] == EP and r["playing"] for r in e._remote_plays.values())


def test_a_late_place_doesnt_count_when_it_was_played_elsewhere_since(tv, monkeypatch):  # noqa: F811
    e, *_ = tv
    tell(e, monkeypatch, 200)
    tell(e, monkeypatch, 60, player="desktop")   # started over there
    assert tell(e, monkeypatch, 640, seq=5, late=40) == {"ok": True, "stale": True}
    assert kept() == 60
