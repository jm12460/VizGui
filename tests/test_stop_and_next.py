"""Stop means stop (R2): the next episode plays only when this one really
reached its end, once, and never because of a Stop, a closed player, a lost
connection or a start that failed. Marking an episode watched is a separate
matter. Fake players; no real VLC or TV."""
import pytest
from PySide6.QtWidgets import QApplication

from vizgui import engine as E, history
from test_local_vlc import FakeClient, FakeRelay, FakeVlc, Steps, sync

EP, NEXT = "/media/e01.mkv", "/media/e02.mkv"


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


# ── VLC on this PC ────────────────────────────────────────────────────────

ENDED = {"idle": True, "busy": False}
OPENING = {"idle": True, "busy": True}
CLOSED = {"idle": True, "busy": False, "closed": True}


def at(pos, dur=1000, state="PLAYING"):
    return {"idle": False, "state": state, "pos": pos, "dur": dur}


@pytest.fixture
def local():
    from vizgui.qmlbridge.localplay import LocalPlayer
    client, vlc, now = FakeClient(), FakeVlc(), [0.0]
    p = LocalPlayer(client, run=sync, vlc=vlc, relay=FakeRelay(), clock=lambda: now[0])
    p.auto_next = True

    def poll(*states):
        for state in states:
            vlc.state = state
            now[0] += 2
            p.poll()
    p.play(EP)
    return p, vlc, client, poll


def starts(vlc):
    return len(vlc.started)


def last_place(client):
    return next(c["pos"] for k, c in reversed(client.commands) if k == "progress")


@pytest.mark.parametrize("pos,saved", [(995, 1000), (985, 985), (400, 400)])
def test_stop_never_plays_the_next_one(local, pos, saved):
    p, vlc, client, poll = local
    poll(at(pos))
    p.transport("stop")
    poll(ENDED, ENDED, ENDED)
    assert starts(vlc) == 1 and last_place(client) == saved     # 995: watched, all the same


def test_vlc_slow_to_stop_still_means_stop(local):
    p, vlc, client, poll = local
    poll(at(995))
    p.transport("stop")
    poll(at(996), at(997), ENDED)                               # it played a moment longer
    assert starts(vlc) == 1


def test_the_real_end_plays_the_next_one_once(local):
    p, vlc, client, poll = local
    poll(at(995))
    vlc.state = ENDED
    p.poll()
    assert starts(vlc) == 2 and p.path == NEXT
    vlc.state = ENDED                                           # still idle while the next opens
    p.poll()
    p.poll()
    assert starts(vlc) == 2


def test_playing_on_after_a_stop_plays_the_next_one_at_the_end(local):
    p, vlc, client, poll = local
    poll(at(300))
    p.transport("stop")
    poll(ENDED)
    p.play(EP, 300)
    poll(at(998), ENDED)
    assert p.path == NEXT


@pytest.mark.parametrize("pos", [995, 400])
def test_closing_vlc_isnt_an_end(local, pos):
    p, vlc, client, poll = local
    poll(at(pos), CLOSED, CLOSED)
    assert starts(vlc) == 1


def test_a_lost_connection_to_vlc_isnt_an_end(local):
    p, vlc, client, poll = local
    poll(at(995), {"idle": True, "busy": True}, {"error": "timed out"}, at(997))
    assert starts(vlc) == 1 and p.now["pos"] == 997


def test_a_short_clip_stopped_or_failing_at_its_start_isnt_finished(local):
    p, vlc, client, poll = local
    poll(at(1, 8), ENDED)                                       # gave up after a second
    assert starts(vlc) == 1
    p.play(EP)
    poll(at(2, 8))
    p.transport("stop")
    poll(ENDED)
    assert starts(vlc) == 2
    p.play(EP)
    poll(at(6, 8), ENDED)                                       # played to its end
    assert p.path == NEXT


def test_a_failed_start_and_closing_the_app_play_nothing(local):
    p, vlc, client, poll = local
    poll(at(995))
    p.close()
    poll(ENDED)
    assert starts(vlc) == 1
    vlc.start = lambda *a, **k: "VLC failed to start"
    p.play(EP)
    poll(ENDED, ENDED)
    assert p.request["state"] == "failed" and not any(k == "neighbor" for k, _ in client.commands)


# ── the server's screens ──────────────────────────────────────────────────

class Tv(FakeVlc):
    name = "TV"

    def available(self):
        return True, ""

    def needs_advance_on_end(self):
        return True

    def shutdown(self):
        pass


@pytest.fixture
def tv(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(E.config, "CFG", {"auto_next": True, "targets": [
        {"type": "cast", "name": "TV", "addr": "192.0.2.1"}, {"type": "vlc", "name": "VLC"}]})
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "next_file", lambda p: NEXT)
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    e = E.Engine(run_async=E.run_sync)
    screen = Tv()
    e.targets = {"cast": screen, "vlc": Tv()}
    e.set_target_index(0)
    screen.state = OPENING
    e.cast(EP)

    def poll(*states):
        for state in states:
            screen.state = state
            e.poll_cast()
    return e, screen, poll


@pytest.mark.parametrize("pos", [995, 985, 400])
def test_stop_on_a_tv_never_plays_the_next_one(tv, pos):
    e, screen, poll = tv
    poll(at(pos))
    e.web_do("transport", {"action": "stop"})
    poll(at(pos + 1), ENDED, ENDED)
    assert starts(screen) == 1
    assert history.place(EP)["finished"] is (pos > 920)         # watched or not: its own question


def test_stop_counts_from_the_press_not_from_when_the_tv_gets_it(tv):
    e, screen, poll = tv
    poll(at(998))
    steps, e._run = Steps(), None
    e._run = steps
    e.web_do("transport", {"action": "stop"})                   # on its way...
    e._run = E.run_sync
    poll(ENDED)                                                 # ...as the episode ends
    assert starts(screen) == 1


def test_a_tvs_real_end_plays_the_next_one_once(tv):
    e, screen, poll = tv
    poll(at(996), ENDED)
    assert starts(screen) == 2 and screen.started[-1][0] == NEXT
    poll(OPENING, ENDED, ENDED)
    assert starts(screen) == 2


def test_stopped_with_the_tvs_own_remote_during_the_credits(tv, caplog):
    """The TV only says it's idle. At 940 of 1000 that's watched, not an end."""
    e, screen, poll = tv
    caplog.set_level("INFO")
    poll(at(940), ENDED)
    assert starts(screen) == 1 and history.place(EP)["finished"]
    assert (e._playback_request or {}).get("state") != "interrupted"   # nothing went wrong
    assert "watched, but not played to its end" in caplog.text


def test_an_ordinary_stop_isnt_logged_as_watched(tv, caplog):
    e, screen, poll = tv
    caplog.set_level("INFO")
    poll(at(524))
    e.web_do("transport", {"action": "stop"})
    poll(ENDED)
    assert "watched" not in caplog.text and not history.place(EP)["finished"]


@pytest.mark.parametrize("lost", [{"idle": True, "busy": True, "error": "no route"}, CLOSED,
                                  {"idle": True, "busy": True}])
def test_losing_the_player_near_the_end_isnt_an_end(tv, lost):
    e, screen, poll = tv
    poll(at(996), lost, lost)
    assert starts(screen) == 1


def test_an_unknown_length_still_plays_on(tv):
    e, screen, poll = tv
    poll(at(900, 0), ENDED)
    assert starts(screen) == 2


def test_a_failed_start_on_the_tv_plays_nothing_else(tv):
    e, screen, poll = tv
    screen.start = lambda *a, **k: "couldn't start"
    e.cast(EP)
    poll(ENDED, ENDED)
    assert starts(screen) == 1 and e._playback_request["state"] == "failed"


def test_a_short_clip_on_the_tv(tv):
    e, screen, poll = tv
    poll(at(2, 8), ENDED)
    assert starts(screen) == 1
    screen.state = OPENING
    e.cast(EP)
    poll(at(8, 8), ENDED)
    assert screen.started[-1][0] == NEXT


# ── how VLC says it was closed ────────────────────────────────────────────

def test_vlc_tells_closed_from_ended(monkeypatch):
    from vizgui.playback import targets as T
    vlc = T.VlcTarget()
    monkeypatch.setattr(T.platforms, "has_vlc", lambda: True)
    monkeypatch.setattr(T.platforms, "supports_mpris", lambda: True)
    monkeypatch.setattr(T, "vlc_any_status", lambda: {"error": "connection refused"})
    assert vlc.status().get("closed") is True
    monkeypatch.setattr(T, "vlc_any_status", lambda: {"state": "STOPPED"})
    assert vlc.status()["idle"] and not vlc.status().get("closed")
    vlc.proc = type("P", (), {"poll": lambda self: None})()       # ours, alive, not answering
    monkeypatch.setattr(T, "vlc_status", lambda: {"error": "timed out"})
    assert vlc.status() == {"idle": True, "busy": True}


# ── from a standalone run on Windows, 2026-12-24 ──────────────────────────

LOST = {"idle": True, "busy": True, "error": "context deadline exceeded"}


def test_a_seek_that_restarts_the_stream_isnt_a_network_failure(tv, monkeypatch, caplog):
    e, screen, poll = tv
    caplog.set_level("INFO")
    noted = []
    monkeypatch.setattr(e, "_record_format_observation", lambda *a, **k: noted.append((a, k)))
    poll(dict(at(100), live=True))
    noted.clear()
    e._run = Steps()                                            # the restart is on its way
    e.jump_to(300)
    assert e._casting
    e._poll_done(dict(LOST))
    assert not e._receiver_unreachable and noted == []
    assert "not armed" not in caplog.text
    e._casting = False                                          # started, and still no answer
    e._poll_done(dict(LOST))
    assert e._receiver_unreachable


def test_a_seek_in_a_converted_stream_says_what_it_does(tv, caplog):
    e, screen, poll = tv
    caplog.set_level("INFO")
    poll(dict(at(100), live=True))
    e.jump_to(300)
    assert "seek ahead from 100s to 300s: restarting the converted stream" in caplog.text
    screen.state = dict(at(5), live=True)
    e.poll_cast()
    e.jump_to(120)
    assert "seek back from 305s to 120s" in caplog.text


@pytest.mark.parametrize("auto,nxt,said", [(True, None, "no next file"), (False, NEXT, "auto-next is off")])
def test_the_last_one_says_it_finished(tv, monkeypatch, caplog, auto, nxt, said):
    e, screen, poll = tv
    caplog.set_level("INFO")
    monkeypatch.setattr(E.media, "next_file", lambda p: nxt)
    e.auto_next = auto
    poll(at(998), ENDED)
    assert f"finished e01.mkv; {said}" in caplog.text and starts(screen) == 1


def test_a_place_never_runs_past_the_end(tv):
    e, screen, poll = tv
    poll(at(183, 180), ENDED)
    assert history.place(EP) == {"pos": 180, "dur": 180, "finished": True}
    history.record("/media/x.mkv", 50, 0)                       # length unknown: as it is
    assert history.place("/media/x.mkv")["pos"] == 50
