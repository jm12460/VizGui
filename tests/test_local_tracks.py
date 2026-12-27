"""Subtitles and audio tracks for "VLC on this PC": listed by the server,
picked in the window, given to VLC. The last test goes the whole way with a
real VLC, over the encrypted link; everything else is a fake or synthetic."""
import json
import os
import shutil
import subprocess
import time
import urllib.request

import pytest

from test_local_vlc import FakeVlc, backend, player, qapp   # noqa: F401 - fixture
from test_paused_stream import server                       # noqa: F401 - fixture
from vizgui import platforms, securelink, vlc
from vizgui.playback import targets
from vizgui.qmlbridge import localplay, localtracks
from vizgui.qmlbridge.playback import describe
from vizgui.server_client import ServerClient

LINES = "1\n00:00:01,000 --> 00:00:50,000\n{}\n"
TRACKS = {"ok": True,
          "audio": [{"i": 0, "label": "eng"}, {"i": 1, "label": "ger"}],
          "subs": [{"i": 0, "si": 0, "label": "eng", "external": False},
                   {"i": 1, "si": None, "label": "e01.en.srt", "external": True}]}
AT_130 = {"idle": False, "state": "PLAYING", "pos": 130, "dur": 1300}


# ── the server ────────────────────────────────────────────────────────────

def client_of(server):                          # noqa: F811
    """A desktop's client, over the encrypted link."""
    c = ServerClient.__new__(ServerClient)
    c.stream_url = lambda path: f"https://127.0.0.1:{server.server_port}{path}"
    c.open_stream = lambda request, timeout: securelink.opener(server.fingerprint).open(
        request, timeout=timeout)

    def ask(path, body=None):
        request = urllib.request.Request(
            c.stream_url(path), data=None if body is None else json.dumps(body).encode(),
            headers={"X-Viz-Token": "secret", "Content-Type": "application/json"})
        try:
            with c.open_stream(request, 10) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            return json.load(exc)
    c._request = ask
    return c


@pytest.fixture
def film(server):                               # noqa: F811
    path = server.media / "Film.mkv"
    path.write_bytes(b"not really a film")
    (server.media / "Film.en.srt").write_text(LINES.format("BESIDE IT"))
    return path


def test_the_server_lists_tracks_without_its_paths(server, film, monkeypatch):    # noqa: F811
    monkeypatch.setattr("vizgui.probe._ffprobe_json", lambda path: {"streams": [
        {"codec_type": "audio", "index": 1, "channels": 2, "tags": {"language": "eng"}},
        {"codec_type": "subtitle", "index": 2, "codec_name": "ass", "tags": {"language": "ger"}}]})
    answer = client_of(server).media_tracks(str(film))
    assert [t["label"] for t in answer["audio"]] == ["eng (stereo)"]
    assert [(t["label"], t["si"], t["external"]) for t in answer["subs"]] == [
        ("ger", 0, False), ("Film.en.srt", None, True)]
    assert str(server.media) not in json.dumps(answer)


def test_only_subtitles_of_that_video_can_be_asked_for(server, film, tmp_path):   # noqa: F811
    outside = tmp_path / "Film.secret.srt"
    outside.write_text("not in a source folder")
    (server.media / "Other.srt").write_text("another film's")
    (server.media / "Film.away.srt").symlink_to(outside)
    client = client_of(server)
    assert client.request_media(str(film), subtitle="Film.en.srt")["ok"]
    for name in ("Other.srt", "../Film.secret.srt", str(outside), "Film.mkv", "Film.away.srt",
                 "", 5, ["Film.en.srt"]):
        assert not client.request_media(str(film), subtitle=name).get("ok"), name
    assert not client.media_tracks(str(outside))["ok"]
    assert not client.media_tracks("")["ok"]


def test_the_list_needs_a_paired_device(server, film):       # noqa: F811
    request = urllib.request.Request(
        f"https://127.0.0.1:{server.server_port}/api/tracks?path={film}")
    with pytest.raises(urllib.error.HTTPError) as refused:
        securelink.opener(server.fingerprint).open(request, timeout=10)
    assert refused.value.code == 401


def test_a_subtitle_file_is_fetched_and_doesnt_stay(server, film, monkeypatch):   # noqa: F811
    files = localtracks.SubtitleFiles(client_of(server))
    listed = {"subs": [{"i": 0, "si": None, "label": "Film.en.srt", "external": True},
                       {"i": 1, "si": None, "label": "Film.gone.srt", "external": True}]}
    local = files.option(str(film), listed, 0)["external"]
    assert local.endswith(".srt") and "BESIDE IT" in open(local, encoding="utf-8").read()
    if os.name == "posix":
        assert os.stat(os.path.dirname(local)).st_mode & 0o077 == 0
    with pytest.raises(ValueError):
        files.option(str(film), listed, 1)
    monkeypatch.setattr(localtracks, "MAX_BYTES", 5)
    with pytest.raises(ValueError):
        files.option(str(film), listed, 0)
    files.close()
    assert not os.path.exists(local)


# ── picking, in the window ────────────────────────────────────────────────

class Vlc(FakeVlc):
    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.started.append((resume, audio, sub))
        return "playing"


@pytest.fixture
def playing():
    p, client, _, _ = player()
    p._vlc = Vlc()
    client.media_tracks = lambda path: TRACKS
    p.messages = []
    p.message.connect(lambda tone, text: p.messages.append((tone, text)))
    p.play("/media/e01.mkv", 100)
    p._vlc.state = dict(AT_130)
    p.poll()
    return p


def test_a_pick_opens_it_again_at_the_same_place(playing):
    p = playing
    p.select_audio(1)
    assert p._vlc.started == [(100, None, None), (130, 1, None)]
    p.poll()
    p.select_subtitle(0)
    p.poll()
    p.select_subtitle(None)
    assert p._vlc.started[2:] == [(130, 1, {"si": 0}), (130, 1, False)]
    p.poll()
    p.select_subtitle(None)                     # as it already is
    p.select_audio(1)
    assert len(p._vlc.started) == 4
    p.play("/media/e02.mkv")                    # another one: as VLC would
    assert p._vlc.started[-1] == (0, None, None)


def test_play_after_stop_keeps_the_pick(playing):
    p = playing
    p.select_audio(1)
    p.poll()
    p.stop()
    p._vlc.state = {"idle": True, "busy": False}
    p.poll()
    assert not p.pickable()                     # nothing plays: nothing to pick
    p.select_audio(0)
    p.transport("playpause")
    assert p._vlc.started[-1] == (130, 1, None) and len(p._vlc.started) == 3


def test_subtitles_that_cant_be_fetched_are_said_and_it_plays_on(playing):
    p = playing
    p._client.request_media = lambda path, player="vlc", subtitle=None: (
        {"ok": True, "url": "/media/T"} if subtitle is None else {"ok": False, "error": "gone"})
    p.select_subtitle(1)
    assert p._vlc.started[-1] == (130, None, False)
    assert p.messages == [("error", targets.NO_SUBTITLES)] and p.sub == localtracks.OFF


@pytest.mark.parametrize("answer", [{"ok": False, "error": "not found"}, None, "x", OSError("gone")])
def test_an_older_server_only_means_no_choice(answer):
    p, client, vlc_here, _ = player()

    def media_tracks(path):
        if isinstance(answer, Exception):
            raise answer
        return answer
    client.media_tracks = media_tracks
    p.play("/media/e01.mkv", 100)
    vlc_here.state = dict(AT_130)
    p.poll()
    assert p.now["state"] == "PLAYING" and not p.pickable()


def test_a_vlc_opened_by_hand_offers_nothing(playing):
    playing._vlc.mode = "mpris"                 # it can't be given such options
    assert not playing.pickable()
    playing.select_audio(1)
    assert len(playing._vlc.started) == 1


def test_the_window_shows_the_buttons_and_they_work():
    b, controller, local = backend()
    local._client.media_tracks = lambda path: TRACKS
    local._vlc = Vlc()
    b.command("target", index=2)
    b.command("cast", path="/media/e01.mkv", resume=100)
    assert describe(b.status)["subtitleTracks"] == []        # still starting
    local._vlc.state = dict(AT_130)
    local.poll()
    shown = describe(b.status)
    assert [t["label"] for t in shown["audioTracks"]] == ["eng", "ger"]
    assert [t["label"] for t in shown["subtitleTracks"]] == ["eng", "e01.en.srt"]
    b.command("sub", i=0)
    local.poll()
    assert b.status["subs"]["current"] == 0
    b.command("audio", i=1)
    local.poll()
    assert b.status["audio"]["current"] == 1
    b.command("sub", i=None)
    assert local._vlc.started == [(100, None, None), (130, None, {"si": 0}), (130, 1, {"si": 0}),
                                  (130, 1, False)]
    assert not [kind for kind, _ in controller.sent if kind in ("audio", "sub")]
    local.poll()
    b.command("target", index=0)
    assert not (b.status.get("subs") or {}).get("tracks")    # the TV's own again


# ── all the way, with real VLC ────────────────────────────────────────────

@pytest.mark.skipif(not (shutil.which("vlc") and shutil.which("ffmpeg")) or os.name != "posix",
                    reason="needs VLC and ffmpeg")
def test_real_vlc_plays_the_tracks_that_were_picked(server, tmp_path, monkeypatch):   # noqa: F811
    """Each track has a codec of its own, so VLC's log says which it opened."""
    for name, text in (("a", "FIRST"), ("b", "SECOND")):
        (tmp_path / f"{name}.srt").write_text(LINES.format(text))
    path = server.media / "Film.mkv"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=60",
                    "-f", "lavfi", "-i", "sine=440:d=60", "-f", "lavfi", "-i", "sine=880:d=60",
                    "-i", str(tmp_path / "a.srt"), "-i", str(tmp_path / "b.srt"), "-map", "0",
                    "-map", "1", "-map", "2", "-map", "3", "-map", "4", "-c:v", "mpeg4",
                    "-c:a:0", "flac", "-c:a:1", "mp2", "-c:s:0", "srt", "-c:s:1", "ass",
                    str(path)], check=True, timeout=60)
    (server.media / "Film.en.srt").write_text(LINES.format("BESIDE IT"))
    out, port = tmp_path / "vlc.log", server.server_port + 1 if server.server_port < 65000 else 40123
    quiet = tmp_path / "vlc-without-a-window"
    quiet.write_text(f'#!/bin/sh\nexec {shutil.which("vlc")} "$@" -vv --no-color --intf dummy '
                     '--vout dummy --aout dummy --no-dbus\n')
    quiet.chmod(0o700)
    for where in (vlc, targets):
        monkeypatch.setattr(where, "VLC_PORT", port)
    monkeypatch.setattr(vlc, "VLC_URL", f"http://127.0.0.1:{port}/requests/status.xml")
    monkeypatch.setattr(vlc, "VLC_PLAYLIST_URL", f"http://127.0.0.1:{port}/requests/playlist.xml")
    monkeypatch.setattr(targets, "CASTER_LOG", str(out))
    monkeypatch.setattr(targets, "mpris_running", lambda *a: False)
    monkeypatch.setattr(platforms, "vlc_exe", lambda: str(quiet))
    monkeypatch.setattr(platforms, "desktop_env", lambda: (None, True))

    client, own = client_of(server), targets.VlcTarget()
    client.command = lambda kind, **payload: {"ok": True}
    p = localplay.LocalPlayer(client, vlc=own, relay=server.relay,
                              run=lambda fn, done=None: (done or (lambda r: None))(fn()))
    read = 0

    def opened(place):
        """What VLC opened since the last look, once it plays past ``place``."""
        nonlocal read
        until = time.monotonic() + 15
        while time.monotonic() < until and not (p.now and p.now["pos"] >= place + 1):
            time.sleep(0.2)
            p.poll()
        assert p.now and place <= p.now["pos"] < place + 12, p.now
        time.sleep(0.5)
        text = out.read_text(errors="replace")
        new, read = text[read:], len(text)
        return {name for name, says in (("flac", 'audio decoder module "flac"'),
                                        ("mp2", 'audio decoder module "mpg123"'),
                                        ("srt", 'spu decoder module "subsdec"'),
                                        ("ass", 'spu decoder module "libass"'),
                                        ("file", "detected SubRIP format")) if says in new}
    try:
        p.play(str(path), 10)
        assert "flac" in opened(10)
        assert [t["label"] for t in p.pickable()["subs"]][-1] == "Film.en.srt"
        p.select_audio(1)
        assert "mp2" in opened(11)
        p.select_subtitle(1)
        assert {"mp2", "ass"} <= opened(12)
        p.select_subtitle(2)                                 # the file next to it
        assert {"mp2", "srt", "file"} <= opened(13)
        p.select_subtitle(None)
        assert not {"srt", "ass", "file"} & opened(14)
        p.play(str(path), 20)                                # and nothing of it stays
        assert {"flac"} <= opened(20) - {"mp2", "file"}
    finally:
        p._timer.stop()
        if own.proc:
            own.proc.kill()
            own.proc.wait(5)
