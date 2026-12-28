import os
from unittest import mock

import pytest

from vizgui import engine as E
from engine_parts import engine_patched, patch_engine


class FakeTarget:
    """A playback target stub (no device I/O)."""
    name = "Fake"

    def __init__(self, avail=(True, ""), native=False, advance=False):
        self._avail = avail
        self._native = native
        self._advance = advance
        self.started = None
        # realistic "playing" status so a synchronous poll (run_sync) after a cast
        # doesn't immediately report idle and clear the just-set state
        self._status = {"idle": False, "state": "PLAYING", "pos": 0, "dur": 100, "file": "x"}

    def available(self):
        return self._avail

    def start(self, path, items, auto_next, resume, audio, sub):
        self.started = (path, items, resume, audio, sub)
        return "playing"

    def status(self):
        return self._status

    def native_skip(self):
        return self._native

    def needs_advance_on_end(self):
        return self._advance

    def not_ours(self, content):
        return "other" in content

    def shutdown(self):
        pass

    def skip(self, d):
        return True, ""


def make_engine(**target_kw):
    """Engine with a stub target and all config/history writes mocked out."""
    changes = {"n": 0}
    statuses = []
    e = E.Engine(run_async=E.run_sync,
                 on_change=lambda: changes.__setitem__("n", changes["n"] + 1),
                 on_status=statuses.append)
    e.targets = {"cast": FakeTarget(**target_kw), "vlc": FakeTarget(**target_kw)}
    e.active = e.targets["cast"]
    e.target = "cast"
    return e, changes, statuses


CFG = {"targets": [{"type": "cast", "name": "TV", "addr": "1.2.3.4"},
                   {"type": "vlc", "name": "VLC (this PC)"}],
       "sources": [{"name": "Media", "path": "/m"}],
       "web": {"token": "tok", "pin": "123456"},
       "auto_next": True}


def test_web_status_shape():
    e, _, _ = make_engine()
    e.target_index = 1
    with mock.patch.object(E.config, "CFG", CFG):
        r = e.web_status()
    assert r["ok"] and r["target_index"] == 1
    assert [t["name"] for t in r["targets"]] == ["TV (Cast)", "VLC (this PC)"]
    assert r["sources"][0]["name"] == "Media"
    assert set(r["now"]) == {"title", "name", "path", "pos", "dur", "state", "live", "source_dur",
                             "who"}


def test_pair_lockout_after_five():
    e, _, _ = make_engine()
    with mock.patch.object(E.config, "CFG", CFG):
        for _ in range(5):
            assert e.web_pair("000000")["ok"] is False
        r = e.web_pair("123456")                 # right PIN, but must wait
    assert r["ok"] is False and r["locked"] is True and r["retry_after"] == 60


def test_pair_success_resets_fails():
    from copy import deepcopy
    e, _, _ = make_engine()
    with mock.patch.object(E.config, "CFG", deepcopy(CFG)):   # pairing changes the PIN
        e.web_pair("000000")
        r = e.web_pair("123456", "iPhone · Safari")
        from vizgui import devices
        assert r["ok"] is True and r["token"] != "tok" and devices.authorized(r["token"])
        assert [d["name"] for d in devices.listing()] == ["iPhone · Safari"]
    assert e._pair_attempts.fails == 0


def test_pin_changes_after_each_phone_pairs(monkeypatch):
    from copy import deepcopy
    from vizgui import devices
    e, _, _ = make_engine()
    monkeypatch.setattr(E.config, "CFG", deepcopy(CFG))
    before = devices.generation("pin")
    assert e.web_pair("123456")["ok"] is True
    new_pin = E.config.CFG["web"]["pin"]
    assert new_pin != "123456" and len(new_pin) == 6
    assert devices.generation("pin") == before + 1     # in-progress pairings revoked
    stale = e.web_pair("123456")
    assert stale["ok"] is False and stale["used"] is True and "already used" in stale["error"]
    assert e._pair_attempts.fails == 0                   # a stale QR isn't a guess
    assert e.web_pair(new_pin)["ok"] is True
    assert len(devices.listing()) == 2


def test_web_history_excludes_only_currently_playing_item():
    e, _, _ = make_engine()
    e._now_path = "/m/a.mkv"
    with mock.patch.object(E.history, "watch_recent",
                           return_value=[{"path": "/m/a.mkv"}, {"path": "/m/b.mkv"}]):
        items = e.web_history()
    assert [i["path"] for i in items] == ["/m/a.mkv", "/m/b.mkv"]

    e._np_playing = True
    with mock.patch.object(E.history, "watch_recent",
                           return_value=[{"path": "/m/a.mkv"}, {"path": "/m/b.mkv"}]):
        items = e.web_history()
    assert [i["path"] for i in items if not i.get("playing")] == ["/m/b.mkv"]


def test_native_playlist_path_change_saves_old_item_and_updates_title():
    import time
    e, _, _ = make_engine()
    e._now_path = "/m/First episode.mkv"
    e.now_title = "First episode.mkv"
    e._np_pos = 300
    e._np_dur = 1800
    e._np_state = "PLAYING"
    e._np_playing = True
    e._last_save = time.time()
    status = {"idle": False, "state": "PLAYING", "pos": 12, "dur": 1800,
              "file": "Second episode.mkv", "path": "/m/Second episode.mkv"}
    with mock.patch.object(E.history, "record") as record:
        e._poll_done(status)

    record.assert_called_once_with("/m/First episode.mkv", 300, 1800,
                                   "First episode.mkv", who="main")
    assert e._now_path == "/m/Second episode.mkv"
    assert e.now_title == "Second episode.mkv"
    assert e._np_pos == 12


def test_cast_unavailable_sets_message_and_status():
    e, changes, statuses = make_engine(avail=(False, "VLC isn't installed"))
    e.cast("/m/x.mkv")
    assert e._message == "VLC isn't installed"
    assert statuses == ["VLC isn't installed"]
    assert e._now_path == "/m/x.mkv"       # path recorded even though launch refused


def test_cast_launches_and_renders():
    e, changes, _ = make_engine()
    with mock.patch.object(E.history, "set_current"), \
         mock.patch.object(E.probe, "probe", return_value={"audio": [], "subs": [], "chapters": []}), \
         mock.patch.object(E.media, "folder_queue", return_value=["/m/x.mkv"]):
        e.cast("/m/x.mkv")
    assert e._now_path == "/m/x.mkv" and e._casting is False   # run_sync completed
    assert e.active.started[0] == "/m/x.mkv"
    assert changes["n"] > 0


def test_poll_idle_clears_when_not_playing():
    e, _, _ = make_engine()
    e._now_path = "/m/x.mkv"; e.now_title = "x.mkv"
    with mock.patch.object(E.history, "clear_current"):
        e._poll_done({"idle": True, "busy": False})
    assert e._now_path is None and e.now_title is None


def test_stop_then_idle_clears_stale_playing_status():
    """Regression: after Stop the status kept reporting PLAYING 198/222."""
    e, _, _ = make_engine()
    e._now_path = "/m/x.mkv"; e.now_title = "x.mkv"
    e._np_state = "PLAYING"; e._np_pos = 198; e._np_dur = 222
    with mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "record"):
        e._poll_done({"idle": True, "busy": False})      # receiver closed the app
        assert (e._np_state, e._np_pos, e._np_dur) == ("", 0, 0)
        e._now_path = "/m/x.mkv"; e._np_state = "PLAYING"; e._np_pos = 198; e._np_dur = 222
        e._saw_playing = True
        e._poll_done({"idle": True, "busy": False})      # via on_ended
    assert (e._np_state, e._np_pos, e._np_dur) == ("", 0, 0)


def _live_engine(pos, base=923, duration=1352):
    e, _, _ = make_engine(advance=True)
    e._now_path = "/m/ep13.mkv"; e.now_title = "ep13.mkv"; e.auto_next = True
    e.now_live = True; e._resume_base = base; e._np_pos = pos; e._np_dur = 0
    e._np_state = "PLAYING"; e._saw_playing = True
    e._media = {"audio": [], "subs": [], "chapters": [], "duration": duration}
    return e


@pytest.mark.parametrize("pos, press, goes_to", [
    (100, "forward", 1053), (100, "rewind", 993),       # 923 + 100 = 1023 of 1352
    (410, "forward", 1347),                             # 1333: 30 s on is past the end
    (425, "rewind", 1318)])
def test_skipping_in_a_converted_video_stays_inside_it(pos, press, goes_to):
    """Converting from past the end gives an empty stream, and the TV gets stuck on it."""
    e = _live_engine(pos=pos)
    with mock.patch.object(e, "cast") as cast:
        e.transport(getattr(e, press))
    assert cast.call_args.args == ("/m/ep13.mkv", goes_to)


def test_receiver_error_mid_episode_is_not_treated_as_finished():
    """Regression: the TV failed ~25s after a resume at 15:23; VizGui auto-played
    the next episode instead of keeping the place."""
    e = _live_engine(pos=25)
    with mock.patch.object(E.history, "record") as record, \
         mock.patch.object(E.history, "mark_finished") as mark, \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.media, "next_file", return_value="/m/ep14.mkv") as nxt:
        e._poll_done({"idle": True, "busy": False})
    nxt.assert_not_called(); mark.assert_not_called()
    record.assert_called_with("/m/ep13.mkv", 948, 1352, "ep13.mkv", who="main")
    assert e._now_path is None and "stopped playback at 15:48" in e._message


def test_live_episode_reaching_the_end_auto_advances_and_is_finished():
    e = _live_engine(pos=425)                       # 923 + 425 = 1348 of 1352
    with mock.patch.object(E.history, "record") as record, \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "set_current"), \
         mock.patch.object(E.probe, "probe", return_value={"audio": [], "subs": [], "chapters": []}), \
         mock.patch.object(E.media, "folder_queue", return_value=["/m/ep14.mkv"]), \
         mock.patch.object(E.media, "next_file", return_value="/m/ep14.mkv"):
        e._poll_done({"idle": True, "busy": False})
    assert record.call_args_list[0].args[:3] == ("/m/ep13.mkv", 1348, 1352)  # -> finished
    assert e._now_path == "/m/ep14.mkv"


def test_poll_idle_kept_while_casting():
    e, _, _ = make_engine()
    e._now_path = "/m/x.mkv"; e._casting = True
    e._poll_done({"idle": True, "busy": False})
    assert e._now_path == "/m/x.mkv"        # mid-launch -> state preserved


def test_poll_playing_sets_state():
    e, _, _ = make_engine()
    e.target = "vlc"; e.active = e.targets["vlc"]; e._now_path = "/m/x.mkv"
    e._poll_done({"idle": False, "state": "PLAYING", "pos": 42, "dur": 100, "file": "x.mkv"})
    assert e._np_pos == 42 and e._np_dur == 100 and e._np_state == "PLAYING"
    assert e._display_title == "x.mkv" and e._saw_playing is True


def _vlc_playing(now):
    e, _, _ = make_engine()
    e.target = "vlc"; e.active = e.targets["vlc"]; e._now_path = now
    return e


def _status(path):
    return {"idle": False, "state": "PLAYING", "pos": 5, "dur": 100, "file": "ep1.mkv",
            "path": path}


def test_vlc_reporting_the_same_file_differently_is_not_a_new_item():
    """VLC may write the file VizGui started differently (separators, './',
    on Windows letter case): that's not a native playlist change, so nothing
    is saved against a second path and the current file is kept."""
    now = os.path.join(os.path.abspath(os.sep), "m", "Show", "ep1.mkv")
    variants = [os.path.join(os.path.dirname(now), ".", "ep1.mkv")]
    if os.name == "nt":
        variants += [now.replace("\\", "/"), now.upper()]
    for variant in variants:
        e = _vlc_playing(now)
        e.now_title, e._resume_base = "Episode 1", 42
        with mock.patch.object(e, "remember"):
            e._poll_done(_status(variant))
        # An item change resets the resume offset and retitles; neither happened.
        assert (e._now_path, e.now_title, e._resume_base) == (now, "Episode 1", 42)


def test_vlc_moving_to_another_file_is_still_followed():
    now = os.path.join(os.path.abspath(os.sep), "m", "Show", "ep1.mkv")
    other = os.path.join(os.path.dirname(now), "ep2.mkv")
    e = _vlc_playing(now)
    e.now_title, e._resume_base = "Episode 1", 42
    with mock.patch.object(e, "remember"):
        e._poll_done(_status(other))
    assert (e._now_path, e.now_title, e._resume_base) == (other, "ep2.mkv", 0)


def test_on_ended_auto_next():
    e, _, _ = make_engine(advance=True)
    e._now_path = "/m/ep1.mkv"; e.auto_next = True; e._np_dur = 100
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "set_current"), \
         mock.patch.object(E.probe, "probe", return_value={"audio": [], "subs": [], "chapters": []}), \
         mock.patch.object(E.media, "folder_queue", return_value=["/m/ep2.mkv"]), \
         mock.patch.object(E.media, "next_file", return_value="/m/ep2.mkv"):
        e.on_ended()
    assert e._now_path == "/m/ep2.mkv"       # advanced to the next episode


def test_on_ended_clears_when_no_next():
    e, _, _ = make_engine(advance=True)
    e._now_path = "/m/ep1.mkv"; e.auto_next = True; e._np_dur = 100
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.media, "next_file", return_value=None):
        e.on_ended()
    assert e._now_path is None and e._media == {"audio": [], "subs": [], "chapters": []}


class SkipCountingTarget(FakeTarget):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.skips = []

    def skip(self, d):
        self.skips.append(d)
        return True, ""


def _vlc_engine(now_path):
    """VLC over HTTP (native playlist) playing ``now_path``."""
    e, _, _ = make_engine()
    e.targets["vlc"] = SkipCountingTarget(native=True)
    e.target = "vlc"; e.active = e.targets["vlc"]; e._now_path = now_path
    return e


def _cast_patches(nxt=None, prv=None):
    return (mock.patch.object(E.history, "record"),
            mock.patch.object(E.history, "set_current"),
            mock.patch.object(E.probe, "probe",
                              return_value={"audio": [], "subs": [], "chapters": []}),
            mock.patch.object(E.media, "folder_queue", side_effect=lambda p: [p]),
            mock.patch.object(E.media, "next_file", return_value=nxt),
            mock.patch.object(E.media, "prev_file", return_value=prv))


def test_next_plays_the_next_episode_not_the_players_playlist():
    """Regression: with one folder per episode VLC's playlist held only the
    current episode, and Next restarted it."""
    e = _vlc_engine("/m/S28E01/S28E01.mkv")
    patches = _cast_patches(nxt="/m/S28E02/S28E02.mkv")
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        e.go_next()
    assert e.active.skips == []
    assert e.active.started[0] == "/m/S28E02/S28E02.mkv"
    assert e._now_path == "/m/S28E02/S28E02.mkv"


def test_previous_plays_the_previous_episode():
    e = _vlc_engine("/m/S28E02/S28E02.mkv")
    patches = _cast_patches(prv="/m/S28E01/S28E01.mkv")
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        e.go_prev()
    assert e.active.skips == [] and e.active.started[0] == "/m/S28E01/S28E01.mkv"


def test_next_on_the_last_episode_does_nothing():
    e = _vlc_engine("/m/S28E10/S28E10.mkv")
    patches = _cast_patches(nxt=None)
    with patches[0], patches[1], patches[2], patches[3], patches[4], patches[5]:
        e.go_next()
    assert e.active.skips == [] and e.active.started is None
    assert e._now_path == "/m/S28E10/S28E10.mkv"


def test_players_own_skip_only_for_something_vizgui_didnt_start():
    e = _vlc_engine(None)
    e.go_next()
    e.go_prev()
    assert e.active.skips == [1, -1] and e.active.started is None


def test_tick_advances_position():
    e, _, _ = make_engine()
    e._np_playing = True; e._np_dur = 100; e._np_pos = 5
    e.tick()
    assert e._np_pos == 6


def test_tick_caps_at_duration():
    e, _, _ = make_engine()
    e._np_playing = True; e._np_dur = 10; e._np_pos = 10
    e.tick()
    assert e._np_pos == 10                    # clamped


def test_web_do_autonext():
    e, _, _ = make_engine()
    with engine_patched("save_config"), mock.patch.object(E.config, "CFG", dict(CFG)):
        e.web_do("autonext", {"on": False})
    assert e.auto_next is False


def test_web_do_cast_rejects_outside_sources():
    e, _, _ = make_engine()
    called = []
    with engine_patched("web_path_ok", lambda path: False), \
         mock.patch.object(e, "cast", lambda *a, **k: called.append(a)):
        e.web_do("cast", {"path": "/etc/passwd.mp4"})
    assert called == []                       # confinement blocked it


def test_web_do_cast_allows_inside_sources():
    e, _, _ = make_engine()
    e.target_index = 0
    called = []
    with engine_patched("web_path_ok", lambda path: True), \
         mock.patch.object(e, "cast", lambda *a, **k: called.append(a)):
        e.web_do("cast", {"path": "/m/x.mp4", "resume": 30})
    assert called == [("/m/x.mp4", 30)]


def _owned_episode():
    e, _, statuses = make_engine(advance=True)
    e._now_path = "/m/ep1.mkv"; e.now_title = "ep1.mkv"; e.auto_next = True
    e._media = {"audio": [], "subs": [], "chapters": [], "duration": 1300}
    return e, statuses


def _st(content, pos, dur=1300, state="PLAYING", file="ep1.mkv"):
    return {"idle": False, "state": state, "pos": pos, "dur": dur, "file": file,
            "content_id": content}


def test_another_sender_taking_over_releases_our_episode():
    """Another computer or phone casting to the TV must not overwrite our
    place, mark our episode watched, or trigger auto-next when it ends."""
    e, statuses = _owned_episode()
    with mock.patch.object(E.history, "record") as record, \
         mock.patch.object(E.history, "mark_finished") as mark, \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "capture_interrupted", return_value=None), \
         mock.patch.object(E.history, "recover_match") as recover, \
         mock.patch.object(E.media, "next_file", return_value="/m/ep2.mkv") as nxt:
        e._poll_done(_st("http://me/a", 300))
        e._poll_done(_st("http://me/a", 310))
        record.reset_mock()
        e._poll_done(_st("http://other/b", 10, 6000, file="movie.mkv"))
        record.assert_not_called()                      # one answer isn't enough
        assert e._now_path == "/m/ep1.mkv" and e._np_pos == 310
        e._poll_done(_st("http://other/b", 13, 6000, file="movie.mkv"))
        record.assert_called_once_with("/m/ep1.mkv", 310, 1300, "ep1.mkv", who="main")
        assert e._now_path is None and "place in ep1.mkv was saved" in e._message
        assert any("Another device" in s for s in statuses)
        record.reset_mock()
        for pos in (3000, 5990):
            e._poll_done(_st("http://other/b", pos, 6000, file="movie.mkv"))
            e.tick(); e.remember()
        assert e._display_title == "movie.mkv" and e._np_pos >= 5990
        recover.assert_not_called()
        e._poll_done({"idle": True, "busy": False})
    record.assert_not_called(); mark.assert_not_called(); nxt.assert_not_called()
    assert e.active.started is None and e._foreign_content is None


def test_content_change_confirmed_as_our_own_sender_is_kept():
    e, _ = _owned_episode()
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current") as clear:
        e._poll_done(_st("http://me/a", 300))
        e._poll_done(_st("http://me/a2", 305))
    clear.assert_not_called()
    assert e._now_path == "/m/ep1.mkv" and e._receiver_content_id == "http://me/a2"


def test_casting_again_after_a_takeover_owns_the_receiver():
    e, _ = _owned_episode()
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "set_current"), \
         mock.patch.object(E.probe, "probe", return_value={"audio": [], "subs": [], "chapters": []}), \
         mock.patch.object(E.media, "folder_queue", return_value=["/m/ep1.mkv"]):
        e._poll_done(_st("http://me/a", 300))
        for pos in (10, 13):
            e._poll_done(_st("http://other/b", pos, 6000, file="movie.mkv"))
        assert e._foreign_content == "http://other/b"
        e.cast("/m/ep1.mkv", 310)
    assert e._foreign_content is None and e._now_path == "/m/ep1.mkv"


def test_repeated_receiver_errors_suggest_power_cycling_the_tv():
    """A receiver wedged after an interrupted stream fails every new stream."""
    def fail_once(e):
        with mock.patch.object(E.history, "record"), \
             mock.patch.object(E.history, "clear_current"), \
             mock.patch.object(E.history, "mark_finished"), \
             mock.patch.object(E.media, "next_file", return_value=None):
            e._poll_done({"idle": True, "busy": False})
    first = _live_engine(pos=25)
    fail_once(first)
    assert "unplug" not in first._message
    again = _live_engine(pos=40)
    again._early_stops = list(first._early_stops)     # same engine, next stream
    fail_once(again)
    assert "unplug the TV for 30 seconds" in again._message


def test_early_stop_hint_forgets_old_failures_and_resets_after_a_full_item():
    e = _live_engine(pos=25)
    with mock.patch.object(E.time, "monotonic", return_value=0):
        assert e._note_early_stop() is False
    with mock.patch.object(E.time, "monotonic", return_value=E.Engine.EARLY_STOP_WINDOW + 1):
        assert e._note_early_stop() is False          # the first is too old
    e2 = _live_engine(pos=425)                        # reaches the end
    e2._early_stops = [E.time.monotonic()]
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.media, "next_file", return_value=None):
        e2._poll_done({"idle": True, "busy": False})
    assert e2._early_stops == []


def test_volume_keys_go_to_cast_without_smartcast(monkeypatch):
    e, _, statuses = make_engine()
    calls = []
    e.active.volume = lambda action: calls.append(action) or {"volume": 0.27, "muted": False}
    assert e.volume_via_target()
    e.send_key("volup")
    assert calls == ["up"] and statuses[-1] == "Volume 27%"
    e.active.volume = lambda action: {"volume": 0.27, "muted": True}
    e.send_key("mute")
    assert statuses[-1] == "Muted"
    e.send_key("power")                                    # Vizio-only key
    assert "paired TV" in statuses[-1]
    status = e.web_status()
    assert status["tv_keys"] is False and status["volume"] is True
    del e.active.volume                                    # a target without volume
    assert not e.volume_via_target() and e.web_status()["volume"] is False


def test_smartcast_tv_keeps_tv_keys(monkeypatch):
    e, _, _ = make_engine()
    e.use_tv({"smartcast_host": "10.0.0.5:7345"})
    sent = []
    patch_engine(monkeypatch, "sc_key", lambda *k: sent.append(k) or {})
    e.active.volume = lambda action: {"volume": 0.5, "muted": False}
    e.send_key("volup")
    assert sent and not e.volume_via_target()             # Cast + TV: the TV's volume
    assert e.web_status()["tv_keys"] is True and e.web_status()["volume"] is True
    # VLC plays on this computer: its own volume even with a TV paired.
    vlc_calls = []
    e.targets["vlc"].volume = lambda action: vlc_calls.append(action) or {"volume": 1.0,
                                                                          "muted": False}
    e.active, e.target = e.targets["vlc"], "vlc"
    sent.clear()
    e.send_key("voldown")
    assert vlc_calls == ["down"] and not sent


def test_cast_target_volume_parses_status(monkeypatch):
    from vizgui.playback import targets
    calls = []
    state = {"out": "Idle (Backdrop), volume=0.22 muted=false"}

    def gc(*args, timeout=15, device=None):
        calls.append(args[0])
        if args[0] == "volume-up":
            state["out"] = "Idle (Backdrop), volume=0.27 muted=false"
        if args[0] == "mute":
            state["out"] = "Idle (Backdrop), volume=0.27 muted=true"
        return True, state["out"]
    monkeypatch.setattr(targets, "gc", gc)
    cast = targets.CastTarget.__new__(targets.CastTarget)
    assert cast.volume("up") == {"volume": 0.27, "muted": False}
    assert cast.volume("mute") == {"volume": 0.27, "muted": True}
    assert calls[-2] == "mute" or "mute" in calls
    assert cast.volume("sideways") is None


def test_desktop_panel_enables_volume_without_tv_keys():
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from vizgui.ui.remote import RemotePanel
    QApplication.instance() or QApplication([])
    noop = lambda *a: None
    win = SimpleNamespace(go_prev=noop, go_next=noop, _transport=noop, _t_playpause=None,
                          _t_rewind=None, _t_stop=None, _t_forward=None, send_tv_key=noop)
    panel = RemotePanel(win)
    panel.set_tv_enabled(False, True)
    assert all(w.isEnabled() for w in panel._vol) and len(panel._vol) == 3
    assert not any(w.isEnabled() for w in panel._tv)
    assert panel._vol[0].toolTip() == "Cast volume"
    panel.set_tv_enabled(True)
    assert all(w.isEnabled() for w in panel._tv + panel._vol)


def test_status_carries_the_readable_title():
    """The phone shows now.name, not the release-style file name."""
    from vizgui.engine import _display
    assert _display("King.of.the.Hill.S05E05.1080p.WEBRip.x265-KONTRAST.mkv") == "King of the Hill · S5 E5"
    assert _display("") == "" and _display(None) == ""


# ── which target is active, and what the TV status says ──────────────────

TV = {"type": "cast", "name": "Den TV", "addr": "192.0.2.21",
      "smartcast_host": "192.0.2.21:7345", "auth_token": "new-key"}
LOCAL_VLC = {"type": "vlc", "name": "VLC (this PC)"}


def _with_targets(e, targets, vlc_installed, monkeypatch):
    e.targets["vlc"] = FakeTarget(avail=(True, "") if vlc_installed
                                  else (False, "VLC isn't installed"))
    monkeypatch.setattr(E.config, "CFG", {"targets": targets})


def test_a_tv_added_after_vlc_is_active_when_vlc_isnt_installed(monkeypatch):
    e, _, _ = make_engine()
    _with_targets(e, [LOCAL_VLC, TV], vlc_installed=False, monkeypatch=monkeypatch)
    e.init_target()
    assert (e.target_index, e.target) == (1, "cast")


def test_the_first_target_stays_first_when_it_works(monkeypatch):
    e, _, _ = make_engine()
    _with_targets(e, [LOCAL_VLC, TV], vlc_installed=True, monkeypatch=monkeypatch)
    e.use_tv(dict(TV, auth_token="old-key"))
    e.init_target()
    assert (e.target_index, e.target) == (0, "vlc")
    # VLC active: the TV's address and remote key are read again from the settings
    assert e.tv["auth_token"] == TV["auth_token"] == "new-key"
    assert e.targets["cast"].device["addr"] == TV["addr"]


def test_nothing_usable_falls_back_to_the_first_target(monkeypatch):
    e, _, _ = make_engine(avail=(False, "go-chromecast isn't installed"))
    _with_targets(e, [LOCAL_VLC, TV], vlc_installed=False, monkeypatch=monkeypatch)
    e.init_target()
    assert (e.target_index, e.target) == (0, "vlc")      # says what's missing, as before
    _with_targets(e, [], vlc_installed=False, monkeypatch=monkeypatch)
    e.init_target()
    assert e.target_index == -1


def test_two_engines_each_have_their_own_tv(monkeypatch):
    """Two people watching on two TVs: neither's buttons reach the other's."""
    from vizgui.playback import targets
    asked = []
    monkeypatch.setattr(targets, "gc", lambda *a, device=None, **k: (
        asked.append((a[0], device["addr"])), (True, ""))[1])
    patch_engine(monkeypatch, "sc_key", lambda tv, *k: asked.append(("key", tv["smartcast_host"])) or {})
    monkeypatch.setattr(E.config, "CFG", {"targets": [
        {"type": "cast", "name": "Den TV", "addr": "192.0.2.1", "smartcast_host": "192.0.2.1:7345"},
        {"type": "cast", "name": "Attic TV", "addr": "192.0.2.2", "smartcast_host": "192.0.2.2:7345"}]})
    den, attic = E.Engine(playback_role="observer"), E.Engine(playback_role="observer")
    den.set_target_index(0)
    attic.set_target_index(1)
    asked.clear()
    den.active.pause(), attic.active.pause(), den.send_key("ok"), attic.send_key("ok")
    assert asked == [("togglepause", "192.0.2.1"), ("togglepause", "192.0.2.2"),
                     ("key", "192.0.2.1:7345"), ("key", "192.0.2.2:7345")]


def test_tv_status_says_why_it_failed():
    e, _, _ = make_engine()
    for answer, text in (({"error": "x", "reason": "auth"}, "TV: remote keys need pairing again"),
                         ({"error": "x", "reason": "unreachable"}, "TV: not answering"),
                         ({"error": "x", "reason": "other"}, "TV: answered with an error"),
                         ({"error": "x"}, "TV: answered with an error")):
        e._tv_done(answer)
        assert e._tv_text == text
    e._tv_done({"power": "on", "input": "HDMI-2", "vol": 18, "mute": "Off"})
    assert e._tv_text.startswith("TV on")


def test_web_status_flags_a_tv_problem_only_with_tv_keys(monkeypatch):
    e, _, _ = make_engine()
    monkeypatch.setattr(E.config, "CFG", CFG)
    e._tv_done({"error": "x", "reason": "unreachable"})
    e.use_tv({"smartcast_host": "192.0.2.21:7345"})
    s = e.web_status()
    assert s["tv_problem"] is True and s["tv"] == "TV: not answering"
    e.use_tv({})
    assert e.web_status()["tv_problem"] is False


def test_a_tv_paired_again_while_it_plays_keeps_what_plays(monkeypatch):
    """Setup re-applies the screen's settings: the new key is used, and the
    title stays (without one, windows say "Nothing playing" and Stop is off)."""
    from vizgui import config
    tv = {"type": "cast", "name": "TV", "addr": "192.0.2.5", "auth_token": "old"}
    monkeypatch.setattr(config, "CFG", {"targets": [tv]})
    e = E.Engine(run_async=lambda fn, cb=None: None)
    e.set_target_index(0)
    e._now_path, e.now_title, e._receiver_content_id = "/m/a.mkv", "a.mkv", "http://192.0.2.9:1/a"
    config.CFG["targets"][0] = dict(tv, auth_token="new")
    e.set_target_index(0)
    assert (e.now_title, e._receiver_content_id, e.tv["auth_token"]) == ("a.mkv", "http://192.0.2.9:1/a", "new")
    config.CFG["targets"][0] = dict(tv, addr="192.0.2.6")        # another TV in its place
    e.set_target_index(0)
    assert e.now_title is None and e.targets["cast"].device["addr"] == "192.0.2.6"
