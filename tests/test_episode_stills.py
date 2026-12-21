"""Episode thumbnails: one frame per episode file, cached, served only for
files inside the configured sources."""
import os
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

import pytest

from vizgui import artwork, config, webremote
from vizgui.qmlbridge.library import episode_row, still_path, still_url


@pytest.fixture
def stills(tmp_path):
    with mock.patch.object(artwork, "STILL_DIR", str(tmp_path / "stills")):
        yield tmp_path


def fake_frame(calls):
    def frame(video, dest, at=None, size=None):
        calls.append((video, at, size))
        with open(dest, "wb") as f:
            f.write(b"jpg")
        return True
    return frame


def test_still_is_grabbed_once_and_cached(stills):
    video = stills / "Show.S01E01.mkv"
    video.write_bytes(b"x" * 10)
    calls = []
    first = artwork.episode_still(str(video), frame=fake_frame(calls))
    again = artwork.episode_still(str(video), frame=fake_frame(calls))
    assert first == again and open(first, "rb").read() == b"jpg"
    assert calls == [(str(video), artwork.STILL_AT, artwork.STILL_SIZE)]


def test_replaced_file_gets_a_new_still(stills):
    video = stills / "Show.S01E01.mkv"
    video.write_bytes(b"x")
    calls = []
    first = artwork.episode_still(str(video), frame=fake_frame(calls))
    video.write_bytes(b"longer file")
    second = artwork.episode_still(str(video), frame=fake_frame(calls))
    assert first != second and len(calls) == 2


def test_failed_grab_is_remembered(stills):
    video = stills / "Broken.S01E01.mkv"
    video.write_bytes(b"x")
    calls = []

    def failing(video, dest, at=None, size=None):
        calls.append(video)
        return False
    assert artwork.episode_still(str(video), frame=failing) is None
    assert artwork.episode_still(str(video), frame=failing) is None
    assert len(calls) == 1                                   # not retried right away
    later = lambda: os.path.getmtime(next((stills / "stills").glob("*.miss"))) + artwork.MISS_RETRY + 1
    artwork.episode_still(str(video), frame=failing, now=later)
    assert len(calls) == 2                                   # retried after a week


def test_missing_file_has_no_still(stills):
    assert artwork.episode_still(str(stills / "gone.mkv"), frame=fake_frame([])) is None


def test_still_url_round_trips_awkward_paths():
    path = "/media/tv/Show #1/Season 1/Ep 1 – Café?.mkv"
    url = still_url(path)
    assert url.startswith("image://still/") and "/" not in url[len("image://still/"):]
    assert still_path(url[len("image://still/"):]) == path
    assert still_url("") == ""
    assert episode_row({"path": path, "label": "S01E01"})["still"] == url


# ── HTTP: /api/still ───────────────────────────────────────────────────────

@pytest.fixture
def server(tmp_path, stills):
    media = tmp_path / "media"
    media.mkdir()
    (media / "Show.S01E01.mkv").write_bytes(b"x")
    outside = tmp_path / "private.mkv"
    outside.write_bytes(b"x")
    cfg = {"web": {"token": "secret"}, "sources": [{"path": str(media)}]}
    with mock.patch.object(config, "CFG", cfg), \
         mock.patch.object(artwork, "grab_frame", fake_frame([])):
        httpd = webremote.start_web_server(object(), 0)
        try:
            yield f"http://127.0.0.1:{httpd.server_port}", media, outside
        finally:
            httpd.shutdown()
            httpd.server_close()


def get(url, token="secret"):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"X-Viz-Token": token}), timeout=5)


def test_api_still_serves_frames_for_source_files(server):
    base, media, _ = server
    q = urllib.parse.urlencode({"path": str(media / "Show.S01E01.mkv")})
    with get(f"{base}/api/still?{q}") as r:
        assert r.headers["Content-Type"] == "image/jpeg" and r.read() == b"jpg"


def test_api_still_refuses_files_outside_sources_and_needs_the_token(server):
    base, media, outside = server
    for path in (str(outside), str(media / ".." / "private.mkv"), "", "/etc/passwd"):
        with pytest.raises(urllib.error.HTTPError) as err:
            get(f"{base}/api/still?" + urllib.parse.urlencode({"path": path}))
        assert err.value.code == 404
    with pytest.raises(urllib.error.HTTPError) as err:
        get(f"{base}/api/still?" + urllib.parse.urlencode({"path": str(media / "Show.S01E01.mkv")}),
            token="wrong")
    assert err.value.code == 401
