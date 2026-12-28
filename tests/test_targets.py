from unittest import mock

import pytest

from vizgui.playback.targets import VlcTarget


def test_item_opts_audio_only():
    assert VlcTarget._item_opts(1, None) == [":audio-track=1"]


def test_item_opts_embedded_sub():
    assert VlcTarget._item_opts(None, {"si": 2}) == [":sub-track=2"]


def test_item_opts_external_sub():
    assert VlcTarget._item_opts(0, {"external": "/m/Show.en.srt"}) == \
        [":audio-track=0", ":sub-file=/m/Show.en.srt"]


def test_item_opts_none():
    assert VlcTarget._item_opts(None, None) == []


def test_item_opts_external_takes_priority_over_si():
    # an external sidecar sub has a path but no stream index to burn
    assert VlcTarget._item_opts(None, {"external": "/m/a.srt", "si": None}) == \
        [":sub-file=/m/a.srt"]


# Resume must belong to one input, never become a default for the whole folder.
# VLC's per-input ':option' arguments follow the input they belong to:
# https://github.com/videolan/vlc/blob/3.0.x/src/libvlc.c (GetFilenames).

@pytest.mark.parametrize("resume", [0, 420])
def test_fresh_vlc_resume_does_not_apply_to_next_episode(monkeypatch, resume):
    from unittest.mock import Mock
    from vizgui.playback import targets

    episodes = ["/media/Show/episode 1.mkv", "/media/Show/episode 2.mkv"]
    monkeypatch.setattr(targets, "vlc_status", Mock(side_effect=[{"error": "offline"}, {}]))
    monkeypatch.setattr(targets.platforms, "supports_mpris", lambda: False)
    monkeypatch.setattr(targets.platforms, "vlc_exe", lambda: "test-vlc")
    monkeypatch.setattr(targets.platforms, "desktop_env", lambda: (None, True))
    monkeypatch.setattr(targets.time, "sleep", lambda _: None)
    process = Mock()
    process.poll.return_value = None
    launch = Mock(return_value=process)
    monkeypatch.setattr(targets.platforms, "launch_detached", launch)
    target = VlcTarget()
    assert target.start(episodes[0], episodes, True, resume=resume) == "playing"
    argv = launch.call_args.args[0]
    # Parse only the input section using VLC's preceding-input option rule.
    global_start = next((int(arg.split("=", 1)[1]) for arg in argv
                         if arg.startswith("--start-time=")), 0)
    starts = {}
    current = None
    for arg in argv[argv.index(episodes[0]):]:
        if arg.startswith(":start-time="):
            starts[current] = int(arg.split("=", 1)[1])
        elif not arg.startswith(":"):
            current = arg
            starts[current] = global_start
    assert starts == {episodes[0]: resume, episodes[1]: 0}


@pytest.mark.parametrize("resume", [0, 420])
def test_reused_vlc_overrides_old_global_start_time_for_every_episode(monkeypatch, resume):
    from unittest.mock import Mock
    import urllib.parse
    from vizgui.playback import targets

    episodes = ["/media/Show/episode 1.mkv", "/media/Show/episode 2.mkv",
                "/media/Show/episode 3.mkv"]
    monkeypatch.setattr(targets, "vlc_status", lambda: {})
    command = Mock(return_value=(True, ""))
    monkeypatch.setattr(targets, "vlc_cmd", command)
    monkeypatch.setattr(targets.time, "sleep", lambda _: None)
    launch = Mock(side_effect=AssertionError("must reuse existing VLC"))
    monkeypatch.setattr(targets.platforms, "launch_detached", launch)
    target = VlcTarget()
    assert target.start(episodes[0], episodes, True, resume=resume) == "playing"
    commands = [call.args[0] for call in command.call_args_list]
    queued = [urllib.parse.parse_qs(text) for text in commands
              if text.startswith(("in_play&", "in_enqueue&"))]
    assert [item["input"][0] for item in queued] == episodes
    # The resume point rides on the first item (a seek sent a second later
    # was lost on slow-opening items, such as a stream from a server); every
    # later episode starts at 0, overriding an old global start-time.
    assert f":start-time={resume}" in queued[0].get("option", [])
    assert all(":start-time=0" in item.get("option", []) for item in queued[1:])
    assert [c for c in commands if c.startswith("seek&")] == []


def _fresh_vlc(monkeypatch, desktop):
    from unittest.mock import Mock
    from vizgui.playback import targets

    monkeypatch.setattr(targets, "vlc_status", Mock(side_effect=[{"error": "offline"}, {}]))
    monkeypatch.setattr(targets.platforms, "supports_mpris", lambda: False)
    monkeypatch.setattr(targets.platforms, "vlc_exe", lambda: "test-vlc")
    monkeypatch.setattr(targets.platforms, "desktop_env", lambda: desktop)
    monkeypatch.setattr(targets.time, "sleep", lambda _: None)
    process = Mock()
    process.poll.return_value = None
    launch = Mock(return_value=process)
    monkeypatch.setattr(targets.platforms, "launch_detached", launch)
    return launch


def test_fresh_vlc_gets_the_borrowed_desktop_display(monkeypatch):
    desktop = {"WAYLAND_DISPLAY": "wayland-1", "DISPLAY": ":1"}
    launch = _fresh_vlc(monkeypatch, (desktop, True))
    assert VlcTarget().start("/m/a.mkv", ["/m/a.mkv"], True) == "playing"
    assert launch.call_args.kwargs["env"] is desktop


def test_fresh_vlc_inherits_when_this_process_has_a_display(monkeypatch):
    launch = _fresh_vlc(monkeypatch, (None, True))
    assert VlcTarget().start("/m/a.mkv", ["/m/a.mkv"], True) == "playing"
    assert launch.call_args.kwargs["env"] is None


def test_fresh_vlc_without_a_desktop_says_so_instead_of_launching(monkeypatch):
    launch = _fresh_vlc(monkeypatch, (None, False))
    result = VlcTarget().start("/m/a.mkv", ["/m/a.mkv"], True)
    assert result.startswith("No desktop to show VLC on")
    launch.assert_not_called()



# ── watching a start instead of waiting blindly ────────────────────────────

from vizgui.playback import targets  # noqa: E402 - the tests above import it themselves

class _Clock:
    """time for the targets module: sleeping moves it, nothing waits."""
    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _start(monkeypatch, says, exits_at=None, superseded_at=None, old=None):
    """A CastTarget start whose TV answers says(seconds since launch).
    -> (result, seconds the start took, seconds of status calls)."""
    clock = _Clock()
    monkeypatch.setattr(targets, "time", clock)
    launched = []

    class Caster:
        pid, returncode = 1, 1

        def poll(self):
            return 1 if exits_at is not None and clock.now - launched[0] >= exits_at else None

        def terminate(self):
            pass
    asked = []

    def gc(*args, **kw):
        if args[0] != "status":
            return True, ""
        clock.now += 0.1
        if not launched:
            return True, old or "Idle"
        asked.append(clock.now - launched[0])
        return says(clock.now - launched[0])
    monkeypatch.setattr(targets, "gc", gc)
    monkeypatch.setattr(targets.platforms, "launch_caster",
                        lambda *a, **k: launched.append(clock.now) or Caster())
    monkeypatch.setattr(targets.media, "probe_media", lambda p: None)
    monkeypatch.setattr(targets.media, "symlink_serve", lambda p, folder: p)
    monkeypatch.setattr(targets, "cast_plan", lambda codec, ext: "direct")
    t = targets.CastTarget()
    result = t.start("/m/a.mp4", [], False,
                     current=lambda: superseded_at is None or not launched
                     or clock.now - launched[0] < superseded_at)
    return result, clock.now - launched[0], asked


def _tv(state, content="http://192.0.2.9:1/new"):
    return True, f"Default Media Receiver ({state}), [{content}], time remaining=1s/100s"


def test_a_start_is_over_as_soon_as_the_tv_plays(monkeypatch, caplog):
    caplog.set_level("INFO")
    result, took, _ = _start(monkeypatch, lambda t: _tv("PLAYING" if t > 1.5 else "BUFFERING"))
    assert result == "playing" and 1.5 <= took < 2.3          # it used to be 5 s, always
    assert "the TV says BUFFERING" in caplog.text and "the TV says PLAYING" in caplog.text


def test_a_slow_tv_is_still_given_its_time_then_left_to_the_polls(monkeypatch):
    result, took, asked = _start(monkeypatch, lambda t: _tv("BUFFERING"))
    assert result == "playing" and 5 <= took < 6 and len(asked) <= 10


def test_a_tv_not_answering_during_a_start_changes_nothing(monkeypatch):
    result, took, _ = _start(monkeypatch, lambda t: (False, "context deadline exceeded"))
    assert result == "playing" and took >= 5


def test_a_caster_that_gives_up_is_noticed_at_once(monkeypatch):
    result, took, _ = _start(monkeypatch, lambda t: _tv("BUFFERING"), exits_at=1)
    assert result == targets.LAUNCH_FAILED and took < 1.6


def test_a_second_skip_doesnt_wait_behind_the_first(monkeypatch):
    result, took, _ = _start(monkeypatch, lambda t: _tv("BUFFERING"), superseded_at=1)
    assert "superseded" in result["error"] and took < 1.6


def test_what_played_before_isnt_taken_for_the_new_start(monkeypatch):
    before = "http://192.0.2.9:1/old"
    result, took, _ = _start(
        monkeypatch, lambda t: _tv("PLAYING", before if t < 3 else "http://192.0.2.9:1/new"),
        old=_tv("PLAYING", before)[1])
    assert result == "playing" and 3 <= took < 4


def test_item_opts_off():
    # VLC shows a default track unless it's told not to
    assert VlcTarget._item_opts(None, False) == [":no-spu"]


def test_a_newly_opened_vlc_gets_the_tracks_for_the_first_item_only(monkeypatch):
    """As program options (--sub-file) they applied to whatever played next."""
    launched = []
    monkeypatch.setattr(targets, "vlc_status", lambda: {"error": "no VLC"})
    monkeypatch.setattr(targets, "mpris_running", lambda: False)
    monkeypatch.setattr(targets.platforms, "desktop_env", lambda: (None, True))
    monkeypatch.setattr(targets.platforms, "vlc_exe", lambda: "vlc")
    monkeypatch.setattr(targets.platforms, "launch_detached", lambda args, **k: (
        launched.extend(args), mock.Mock(poll=lambda: 1, pid=1))[1])
    VlcTarget().start("/m/a.mkv", ["/m/a.mkv", "/m/b.mkv"], True, 30, audio=1,
                      sub={"external": "/m/a.srt"})
    assert launched[launched.index("/m/a.mkv"):] == [
        "/m/a.mkv", ":start-time=30", ":audio-track=1", ":sub-file=/m/a.srt", "/m/b.mkv"]
    assert not [a for a in launched if a.startswith(("--audio-track", "--sub"))]
