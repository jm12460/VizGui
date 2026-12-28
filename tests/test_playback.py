import os
import tempfile
from unittest import mock

import pytest

from vizgui.playback import media, targets


# ---- media helpers ----
def test_folder_queue_from_middle():
    with tempfile.TemporaryDirectory() as d:
        for n in ["e01.mkv", "e02.mkv", "e03.mkv", "notes.txt"]:
            open(os.path.join(d, n), "w").close()
        q = media.folder_queue(os.path.join(d, "e02.mkv"))
    assert [os.path.basename(x) for x in q] == ["e02.mkv", "e03.mkv"]


def test_next_and_prev_file():
    with tempfile.TemporaryDirectory() as d:
        for n in ["a.mp4", "b.mp4", "c.mp4"]:
            open(os.path.join(d, n), "w").close()
        b = os.path.join(d, "b.mp4")
        assert os.path.basename(media.next_file(b)) == "c.mp4"
        assert os.path.basename(media.prev_file(b)) == "a.mp4"
        assert media.next_file(os.path.join(d, "c.mp4")) is None
        assert media.prev_file(os.path.join(d, "a.mp4")) is None


def test_symlink_serve_sanitizes_name():
    with tempfile.TemporaryDirectory() as d:
        src = os.path.join(d, "Show +1 (x).mkv")
        open(src, "w").close()
        with mock.patch.object(media, "CACHE", d):
            link = media.symlink_serve(src)
            assert os.path.basename(link) == "Show__1__x_.mkv"
            assert os.path.realpath(link) == os.path.realpath(src)


# ---- CastTarget ----
def test_cast_status_idle():
    t = targets.CastTarget()
    with mock.patch.object(targets, "gc", return_value=(True, "Idle (Backdrop), volume=0.1")):
        assert t.status()["idle"] is True


def test_cast_status_playing_carries_live():
    t = targets.CastTarget(); t.live = True
    line = ("Default Media Receiver (PLAYING), [http://x?media_file=/p/x.mp4&], "
            "time remaining=10s/100s")
    with mock.patch.object(targets, "gc", return_value=(True, line)):
        st = t.status()
    assert st["idle"] is False and st["state"] == "PLAYING" and st["pos"] == 10
    assert st["live"] is True


def test_cast_seek_maps_to_rewind_and_seek():
    t = targets.CastTarget()
    with mock.patch.object(targets, "gc") as g:
        t.seek(-30)
        t.seek(30)
    assert g.call_args_list[0].args == ("rewind", "30")
    assert g.call_args_list[1].args == ("seek", "30")


def test_cast_contract_flags():
    t = targets.CastTarget()
    assert t.needs_advance_on_end() is True
    assert t.native_skip() is False


# ---- VlcTarget ----
def test_vlc_status_stopped_is_idle():
    t = targets.VlcTarget()
    with mock.patch.object(targets, "vlc_any_status",
                           return_value={"state": "STOPPED", "_mode": "http"}):
        assert t.status()["idle"] is True


def test_vlc_status_playing_sets_mode():
    t = targets.VlcTarget()
    with mock.patch.object(targets, "vlc_any_status",
                           return_value={"state": "PLAYING", "pos": 3, "dur": 50,
                                         "file": "f.mkv", "_mode": "http"}):
        st = t.status()
    assert st["idle"] is False and st["file"] == "f.mkv" and t.mode == "http"


def test_vlc_seek_http_vs_mpris():
    t = targets.VlcTarget()
    t.mode = "http"
    with mock.patch.object(targets, "vlc_cmd") as vc:
        t.seek(30); t.seek(-30)
    assert vc.call_args_list[0].args[0] == "seek&val=+30"
    assert vc.call_args_list[1].args[0] == "seek&val=-30"
    t.mode = "mpris"
    with mock.patch.object(targets, "mpris_cmd") as mc:
        t.seek(30); t.seek(-30)
    assert mc.call_args_list[0].args == ("position", "30+")
    assert mc.call_args_list[1].args == ("position", "30-")


def test_vlc_native_skip_and_advance_depend_on_mode():
    t = targets.VlcTarget()
    t.mode = "http"
    assert t.native_skip() is True and t.needs_advance_on_end() is False
    t.mode = "mpris"
    assert t.native_skip() is False and t.needs_advance_on_end() is True


def test_vlc_launch_includes_start_time_on_resume():
    t = targets.VlcTarget()
    captured = {}

    def fake_launch(args, log_path=None, env=None):
        captured["args"] = args
        return mock.Mock(poll=lambda: None, pid=1)

    with mock.patch.object(targets, "vlc_status",
                           side_effect=[{"error": "x"}, {"state": "PLAYING"}]), \
         mock.patch.object(targets.platforms, "supports_mpris", return_value=False), \
         mock.patch.object(targets.platforms, "launch_detached", fake_launch), \
         mock.patch.object(targets.platforms, "vlc_exe", return_value="vlc"), \
         mock.patch.object(targets.platforms, "desktop_env", return_value=(None, True)), \
         mock.patch.object(targets.time, "sleep", lambda *a: None):
        res = t.start("/m/x.mkv", ["/m/x.mkv"], False, resume=300)
    assert res == "playing"
    assert "--start-time=300" not in captured["args"]
    assert captured["args"][-2:] == ["/m/x.mkv", ":start-time=300"]


def test_cast_audio_forces_remux_on_direct():
    t = targets.CastTarget()
    ww = {}

    def fake_ww(path, copy_video=False, start=0, audio=None, sub=None):
        ww.update(copy_video=copy_video, audio=audio, sub=sub)
        return ["ffmpeg"]

    with mock.patch.object(targets, "gc", return_value=(True, "")), \
         mock.patch.object(targets.media, "probe_media", return_value=media.MediaFormatProfile(video_codec="h264")), \
         mock.patch.object(targets, "ffmpeg_command", fake_ww), \
         mock.patch.object(targets.platforms, "has_tool", return_value=True), \
         mock.patch.object(targets.platforms, "launch_caster",
                           return_value=mock.Mock(poll=lambda: None, pid=1, returncode=0)), \
         mock.patch.object(targets.time, "sleep", lambda *a: None):
        res = t.start("/m/x.mp4", ["/m/x.mp4"], False, resume=0, audio=1)
    assert res == "playing" and t.live is True
    assert ww.get("copy_video") is True and ww.get("audio") == 1


def test_cast_sub_forces_transcode():
    t = targets.CastTarget()
    ww = {}

    def fake_ww(path, copy_video=False, start=0, audio=None, sub=None):
        ww.update(copy_video=copy_video, sub=sub)
        return ["ffmpeg"]

    with mock.patch.object(targets, "gc", return_value=(True, "")), \
         mock.patch.object(targets.media, "probe_media", return_value=media.MediaFormatProfile(video_codec="h264")), \
         mock.patch.object(targets, "ffmpeg_command", fake_ww), \
         mock.patch.object(targets, "prepare_subtitle", return_value={"kind": "text", "file": "/c/s.ass"}), \
         mock.patch.object(targets, "can_burn_text_subtitles", return_value=True), \
         mock.patch.object(targets.platforms, "has_tool", return_value=True), \
         mock.patch.object(targets.platforms, "launch_caster",
                           return_value=mock.Mock(poll=lambda: None, pid=1, returncode=0)) as launch, \
         mock.patch.object(targets.time, "sleep", lambda *a: None):
        res = t.start("/m/x.mp4", ["/m/x.mp4"], False, sub={"i": 0, "kind": "text", "si": 0})
    assert res == "playing" and t.live is True
    assert ww.get("copy_video") is False and ww.get("sub") == {"kind": "text", "file": "/c/s.ass"}
    # go-chromecast gets the ffmpeg command after "--", run in the subtitle's folder.
    argv = launch.call_args.args[0]
    assert argv[argv.index("transcode"):] == ["transcode", "--content-type", "video/mp4",
                                              "--", "ffmpeg"]
    assert "--command" not in argv
    assert launch.call_args.kwargs["cwd"] == "/c"


def test_stopping_one_tv_leaves_the_others_files_alone(tmp_path, monkeypatch):
    """Stop used to empty the one folder everything was served from."""
    monkeypatch.setattr(targets, "CACHE", str(tmp_path / "served"))
    monkeypatch.setattr(targets, "gc", lambda *a, **k: (True, ""))
    served = []
    for show, addr in (("Show A", "192.0.2.1"), ("Show B", "192.0.2.2")):
        (tmp_path / show).mkdir()
        (tmp_path / show / "S01E01.mkv").write_text(show)
        cast = targets.CastTarget()
        cast.device = {"addr": addr}
        served.append((cast, media.symlink_serve(str(tmp_path / show / "S01E01.mkv"), cast._folder())))
    (den, den_file), (_, attic_file) = served
    assert [open(f).read() for f in (den_file, attic_file)] == ["Show A", "Show B"]
    den.stop()
    assert not os.path.lexists(den_file) and open(attic_file).read() == "Show B"


def test_subtitles_that_cant_be_loaded_are_said_to_be_missing():
    """Extracting them from a big file on a slow drive can run out of time;
    it then plays without them, which used to look like a bug."""
    t = targets.CastTarget()
    prepared = [None, {"kind": "text", "file": "/c/s.ass"}]
    with mock.patch.object(targets, "gc", return_value=(True, "")), \
         mock.patch.object(targets.media, "probe_media", return_value=media.MediaFormatProfile(video_codec="h264")), \
         mock.patch.object(targets, "prepare_subtitle", side_effect=prepared), \
         mock.patch.object(targets, "can_burn_text_subtitles", return_value=True), \
         mock.patch.object(targets.platforms, "has_tool", return_value=True), \
         mock.patch.object(targets.platforms, "launch_caster",
                           return_value=mock.Mock(poll=lambda: None, pid=1, returncode=0)), \
         mock.patch.object(targets.time, "sleep", lambda *a: None):
        sub = {"i": 0, "kind": "text", "si": 0}
        assert t.start("/m/x.mkv", ["/m/x.mkv"], False, sub=sub) == "playing"
        assert "without subtitles" in t.start_note
        assert t.start("/m/x.mkv", ["/m/x.mkv"], False, sub=sub) == "playing"
        assert t.start_note is None


def test_text_subtitles_without_libass_fail_clearly_before_casting():
    # Found casting from the Flatpak: an ffmpeg without libass has no
    # "subtitles" filter, and the stream used to die after the cast started.
    t = targets.CastTarget()
    with mock.patch.object(targets, "gc", return_value=(True, "")) as gc, \
         mock.patch.object(targets.media, "probe_media", return_value=media.MediaFormatProfile(video_codec="h264")), \
         mock.patch.object(targets, "can_burn_text_subtitles", return_value=False), \
         mock.patch.object(targets.platforms, "has_tool", return_value=True), \
         mock.patch.object(targets.platforms, "launch_caster") as launch, \
         mock.patch.object(targets.time, "sleep", lambda *a: None):
        res = t.start("/m/x.mkv", ["/m/x.mkv"], False, sub={"i": 0, "kind": "text", "si": 0})
    assert "libass" in res and "subtitles" in res
    launch.assert_not_called()
    assert not any(c.args[:1] == ("stop",) for c in gc.call_args_list)   # TV left alone


def test_vlc_own_vlc_stays_http_never_mpris():
    t = targets.VlcTarget()
    t.proc = mock.Mock(poll=lambda: None)    # we launched it, still alive
    t.mode = "mpris"                         # a prior poll had flipped it
    with mock.patch.object(targets, "vlc_status",
                           return_value={"state": "PLAYING", "pos": 5, "dur": 50, "file": "f.mkv"}), \
         mock.patch.object(targets, "vlc_any_status",
                           side_effect=AssertionError("must not consult MPRIS for our own VLC")):
        st = t.status()
    assert st["idle"] is False and t.mode == "http"


@pytest.mark.parametrize("plays, path", [
    ("/media/f.mkv", "/media/f.mkv"), ("http://127.0.0.1:1/stream", ""), ("", "")])
def test_vlc_from_before_a_restart_says_its_file(plays, path):
    """Without it, nothing was saved while it played on."""
    t = targets.VlcTarget()
    with mock.patch.object(targets, "vlc_any_status", return_value={
            "state": "PLAYING", "pos": 5, "dur": 50, "file": "f.mkv", "_mode": "http"}), \
         mock.patch.object(targets, "vlc_playlist_path", return_value=plays):
        st = t.status()
    assert t.mode == "http" and st["path"] == path and st["pos"] == 5


def test_vlc_own_http_hiccup_is_busy_not_idle():
    t = targets.VlcTarget()
    t.proc = mock.Mock(poll=lambda: None)
    with mock.patch.object(targets, "vlc_status", return_value={"error": "timeout"}):
        st = t.status()
    assert st["idle"] is True and st["busy"] is True   # transient, not ended


@pytest.mark.parametrize("resume", [0, 600])
def test_direct_cast_resume_is_part_of_load_not_a_racy_followup_seek(resume):
    t = targets.CastTarget()
    launched = {}
    commands = []

    def fake_gc(*args, **kwargs):
        commands.append(args)
        if args[0] == "seek-to":
            return False, "media not yet initialised"
        return True, ""

    def launch(args, **kwargs):
        launched["args"] = args
        return mock.Mock(poll=lambda: None, pid=5, returncode=0)

    with mock.patch.object(targets, "gc", side_effect=fake_gc), \
         mock.patch.object(targets.media, "probe_media", return_value=media.MediaFormatProfile(video_codec="h264")), \
         mock.patch.object(targets.media, "symlink_serve", return_value="/cache/episode.mp4"), \
         mock.patch.object(targets.platforms, "launch_caster", side_effect=launch), \
         mock.patch.object(targets.time, "sleep", lambda _: None):
        assert t.start("/media/episode.mp4", ["/media/episode.mp4"], False,
                       resume=resume) == "playing"
    args = launched["args"]
    assert args[args.index("load"):] == ["load", "--start-time", str(resume),
                                        "/cache/episode.mp4"]
    assert not any(cmd[0] == "seek-to" for cmd in commands)


def test_cast_status_failure_is_unknown_not_confirmed_idle():
    t = targets.CastTarget()
    with mock.patch.object(targets, "gc", return_value=(False, "connection refused")):
        status = t.status()
    assert status["busy"] is True
    assert status["error"] == "connection refused"


def test_4k_fallback_matches_only_running_sender_endpoint(monkeypatch):
    t = targets.CastTarget()
    t._fallback_host = '192.0.2.3'
    t.handle = mock.Mock(poll=lambda: None, pid=123)
    monkeypatch.setattr(targets.platforms, 'process_listens_on_port',
                        lambda pid, port: (pid, port) == (123, 12345))
    assert t.owns_buffering_content('http://192.0.2.3:12345/?media_file=pipe_output')
    assert not t.owns_buffering_content('http://192.0.2.4:12345/?media_file=pipe_output')
    assert not t.owns_buffering_content('http://192.0.2.3:12346/?media_file=pipe_output')
    t.handle.poll = lambda: 0
    assert not t.owns_buffering_content('http://192.0.2.3:12345/?media_file=pipe_output')


def test_sender_verification_distinguishes_unknown_from_other_stream(monkeypatch):
    t = targets.CastTarget()
    t._fallback_host = '192.0.2.3'
    t.handle = mock.Mock(poll=lambda: None, pid=123)
    monkeypatch.setattr(targets.platforms, 'process_listens_on_port', lambda *_: None)
    assert t.sender_matches_content('http://192.0.2.3:12345/video') is None
    assert t.sender_matches_content('http://192.0.2.4:12345/video') is False
    assert t.sender_matches_content('missing') is None


# ---- Next/Previous follow the library's show order ----
def _episode_folders(d, n):
    """One folder per episode; returns the files in order."""
    files = []
    for i in range(1, n + 1):
        folder = os.path.join(d, f"Show.S01E{i:02d}")
        os.mkdir(folder)
        files.append(os.path.join(folder, f"Show.S01E{i:02d}.mkv"))
        open(files[-1], "w").close()
    return files


def test_next_and_prev_cross_episode_folders_in_library_order():
    with tempfile.TemporaryDirectory() as d:
        eps = _episode_folders(d, 3)
        with mock.patch.object(media, "_library_order", return_value=eps):
            assert media.next_file(eps[0]) == eps[1]
            assert media.prev_file(eps[1]) == eps[0]
            assert media.next_file(eps[2]) is None        # last: nothing, not a restart
            assert media.folder_queue(eps[1]) == eps[1:]


def test_without_the_library_each_episode_folder_is_alone():
    with tempfile.TemporaryDirectory() as d:
        eps = _episode_folders(d, 2)
        with mock.patch.object(media, "_library_order", return_value=None):
            assert media.next_file(eps[0]) is None
            assert media.folder_queue(eps[0]) == [eps[0]]


def test_folder_order_when_the_file_isnt_in_the_library_order():
    with tempfile.TemporaryDirectory() as d:
        for n in ["a.mp4", "b.mp4"]:
            open(os.path.join(d, n), "w").close()
        a = os.path.join(d, "a.mp4")
        with mock.patch.object(media, "_library_order", return_value=["/elsewhere/x.mkv"]):
            assert media.next_file(a) == os.path.join(d, "b.mp4")


def test_queue_is_capped_but_next_still_advances():
    eps = [f"/m/Show.S01E{i:03d}.mkv" for i in range(1, 121)]
    with mock.patch.object(media, "_library_order", return_value=eps):
        assert media.folder_queue(eps[0]) == eps[:media.QUEUE_LIMIT]
        last_queued = eps[media.QUEUE_LIMIT - 1]
        assert media.next_file(last_queued) == eps[media.QUEUE_LIMIT]
