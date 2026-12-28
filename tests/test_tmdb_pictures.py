"""Pictures made before there was a TMDB key are replaced by TMDB's, and
episodes get TMDB's too (2026-12-27: a key only filled in what had none)."""
import os
import threading
import time
from unittest import mock

import pytest

from vizgui import artwork, config, webremote
from vizgui.qmlbridge import library as bridge

KEY = "0123456789abcdef"
FOUND = {"id": 5, "name": "The Show", "overview": "o", "year": 2001, "poster": "/p.jpg"}
SEASON = {"episodes": [{"episode_number": 1, "name": "Pilot", "overview": "", "still_path": "/s1.jpg"},
                       {"episode_number": 2, "name": "Two", "overview": "", "still_path": None},
                       {"episode_number": 3, "name": "Three", "overview": "", "still_path": "/../../x.jpg"}]}


@pytest.fixture
def art(tmp_path, monkeypatch):
    for name, sub in (("ART_DIR", ""), ("POSTER_DIR", "posters"), ("STILL_DIR", "stills"),
                      ("META_PATH", "meta.json"), ("CONFIG_PATH", "none.json")):
        monkeypatch.setattr(artwork, name, str(tmp_path / sub))
    monkeypatch.setattr(config, "CFG", {"library": {"tmdb_key": "k"}})
    monkeypatch.setitem(artwork._no_answer, "key", None)
    (tmp_path / "posters").mkdir()
    return tmp_path


def item(**kw):
    return {"key": KEY, "kind": "show", "title": "Show", "year": 2001, "folder": None,
            "episodes": [{"path": "/m/e1.mkv"}], **kw}


def frame_from_before(art):
    p = art / "posters" / (KEY + ".jpg")
    p.write_bytes(b"frame")
    os.utime(p, (1000, 1000))
    return p


def save(url, dest):
    with open(dest, "wb") as f:
        f.write(url.encode())


def test_a_picture_from_before_the_key_is_replaced_once(art):
    old, tmdb = frame_from_before(art), mock.Mock(return_value=FOUND)
    before = artwork.art_version(KEY)
    for _ in range(3):
        assert artwork.poster_path(item(), tmdb=tmdb, download=save) == str(old)
    assert old.read_bytes().endswith(b"/p.jpg") and tmdb.call_count == 1
    assert artwork.art_version(KEY) not in ("", before)          # whoever kept the old one asks again


@pytest.mark.parametrize("found", [None, {**FOUND, "poster": None}])
def test_when_tmdb_has_none_the_old_picture_stays(art, found):
    old, tmdb, frame = frame_from_before(art), mock.Mock(return_value=found), mock.Mock()
    for _ in range(2):
        assert artwork.poster_path(item(), tmdb=tmdb, download=save, frame=frame) == str(old)
    assert old.read_bytes() == b"frame" and tmdb.call_count == 1
    frame.assert_not_called()


def test_without_a_key_nothing_is_asked(art, monkeypatch):
    monkeypatch.setattr(config, "CFG", {})
    old, tmdb = frame_from_before(art), mock.Mock()
    assert artwork.poster_path(item(), tmdb=tmdb) == str(old)
    tmdb.assert_not_called()
    assert artwork.art_version(KEY) == f"{1000 * 1000:x}" and artwork.art_version("f" * 16) == ""


@pytest.mark.parametrize("fails", ["lookup", "download"])
def test_if_tmdb_doesnt_answer_the_old_one_shows_at_once_and_its_tried_later(art, fails):
    old = frame_from_before(art)
    offline = mock.Mock(side_effect=OSError("offline"))
    tmdb = offline if fails == "lookup" else mock.Mock(return_value=FOUND)
    for _ in range(3):                                           # one wait, not one per picture
        assert artwork.poster_path(item(), tmdb=tmdb, download=offline) == str(old)
    assert old.read_bytes() == b"frame" and offline.call_count == 1
    artwork._no_answer["at"] -= artwork.TMDB_REST + 1
    artwork.poster_path(item(), tmdb=mock.Mock(return_value=FOUND), download=save)
    assert old.read_bytes() != b"frame"


# ── episodes ───────────────────────────────────────────────────────────────

def test_an_episode_gets_tmdbs_picture(art, monkeypatch):
    monkeypatch.setattr(artwork, "tmdb_lookup", mock.Mock(return_value=FOUND))
    get, download = mock.Mock(return_value=SEASON), mock.Mock(side_effect=save)
    monkeypatch.setattr(artwork, "_tmdb_get", get)
    monkeypatch.setattr(artwork, "_download", save)
    for _ in range(2):                                           # its show wasn't looked up yet either
        path = artwork.tmdb_still(item(), 1, 1, download=download)
    assert os.path.basename(path) == "tmdb-s1.jpg" and download.call_count == 1 and get.call_count == 1
    assert download.call_args.args[0] == artwork.TMDB_STILL + "/s1.jpg"
    for number in (2, 3, 9, None):                               # none, an odd name, not listed, no number
        assert artwork.tmdb_still(item(), 1, number, download=download) is None
    assert download.call_count == 1


def test_the_rest_of_the_season_comes_along_a_few_at_a_time(art, monkeypatch):
    season = {"episodes": [{"episode_number": n, "name": "", "overview": "", "still_path": f"/e{n}.jpg"}
                           for n in range(1, 21)]}
    artwork._save_meta_entry(KEY, {"tmdb_id": 5, "tmdb_checked": True})
    monkeypatch.setattr(artwork, "_tmdb_get", mock.Mock(return_value=season))
    lock, now, most, urls = threading.Lock(), [0], [0], []

    def download(url, dest):
        with lock:
            now[0] += 1
            most[0] = max(most[0], now[0])
            urls.append(url)
        time.sleep(0.01)
        save(url, dest)
        with lock:
            now[0] -= 1
    for n in range(1, 21):                                       # as the window asks
        assert os.path.basename(artwork.tmdb_still(item(), 1, n, download=download)) == f"tmdb-e{n}.jpg"
    assert len(urls) == len(set(urls)) == 20                     # each once
    assert 1 < most[0] <= artwork.STILLS_AT_ONCE + 1


def test_a_season_read_by_an_older_version_is_read_again_for_its_pictures(art):
    old = {"1": {"name": "Pilot", "overview": ""}}
    artwork._save_meta_entry(KEY, {"tmdb_id": 5, "tmdb_checked": True, "seasons": {"1": {"ts": 1000, "episodes": old}}})
    offline = mock.Mock(side_effect=OSError("offline"))
    for _ in range(2):
        assert artwork.season_episodes(KEY, 1, get=offline, now=lambda: 1001) == old
    assert offline.call_count == 1
    artwork.forget_misses()
    get = mock.Mock(return_value=SEASON)
    for _ in range(2):
        assert artwork.season_episodes(KEY, 1, get=get, now=lambda: 1002)["1"]["still"] == "/s1.jpg"
    assert get.call_count == 1


def test_refresh_retries_a_season_that_failed(art):
    good = {"ts": 1, "episodes": {}}
    artwork._save_meta_entry(KEY, {"tmdb_id": 5, "tmdb_checked": True,
                                   "seasons": {"1": good, "2": {"ts": 1, "miss": True}}})
    artwork.forget_misses()
    assert artwork.meta(KEY) == {"tmdb_id": 5, "tmdb_checked": True, "seasons": {"1": good}}


@pytest.mark.parametrize("episode, tmdb, shown", [
    ({"season": 1, "episode": 1}, "/art/tmdb.jpg", "/art/tmdb.jpg"),
    ({"season": 1, "episode": 1}, None, "/art/frame.jpg"),
    ({"season": 1, "episode": 1, "arc": "Romance Dawn"}, "/art/tmdb.jpg", "/art/frame.jpg"),
    (None, "/art/tmdb.jpg", "/art/frame.jpg")])                  # not in the library
def test_which_picture_an_episode_file_shows(art, monkeypatch, episode, tmdb, shown):
    monkeypatch.setattr(webremote.LIBRARY, "episode_at", lambda path: (item() if episode else None, episode))
    monkeypatch.setattr(artwork, "tmdb_still", lambda *a: tmdb)
    monkeypatch.setattr(artwork, "episode_still", lambda path: "/art/frame.jpg")
    assert webremote.episode_picture("/m/e1.mkv") == shown


def test_the_window_asks_again_for_a_picture_that_changed():
    assert bridge._art({"key": KEY, "art_v": "3e8t"}) == f"image://art/{KEY}?3e8t"
    assert bridge._art({"key": KEY}) == f"image://art/{KEY}" and bridge._art({}) == ""
    path = "/m/Show #1/S01E01 ?.mkv"
    url = bridge.still_url(path, "/s-1.jpg")
    assert url.endswith("?s1jpg") and url != bridge.still_url(path)
    assert bridge.still_path(url.removeprefix("image://still/")) == path
    asked = mock.Mock(**{"art.return_value": None, "still.return_value": None})
    bridge.ArtProvider(asked).requestImage(f"{KEY}?3e8t", None, mock.Mock())
    bridge.StillProvider(asked).requestImage(url.removeprefix("image://still/"), None, mock.Mock())
    asked.art.assert_called_once_with(KEY)
    asked.still.assert_called_once_with(path)
