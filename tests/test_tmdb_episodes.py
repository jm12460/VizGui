"""TMDB episode names on the show page: fetched per season only with a key
and the show's TMDB match, cached, and only where the file name has none."""
from unittest import mock

import pytest

from vizgui import artwork, webremote


@pytest.fixture
def meta_dir(tmp_path):
    with mock.patch.object(artwork, "ART_DIR", str(tmp_path)), \
         mock.patch.object(artwork, "META_PATH", str(tmp_path / "meta.json")):
        yield tmp_path


SEASON5 = {"episodes": [{"episode_number": 5, "name": "High Anxiety", "overview": "Hank's dad visits.",
                         "still_path": "/ha.jpg"},
                        {"episode_number": 6, "name": "Naked Ambition", "overview": ""}]}


def test_season_names_are_fetched_once_and_cached(meta_dir):
    artwork._save_meta_entry("k1", {"tmdb_id": 2122, "tmdb_checked": True})
    calls = []
    def get(path, params, key):
        calls.append(path)
        return SEASON5
    first = artwork.season_episodes("k1", 5, api_key="key", get=get, now=lambda: 1000)
    again = artwork.season_episodes("k1", 5, api_key="key", get=get, now=lambda: 2000)
    assert first == again == {"5": {"name": "High Anxiety", "overview": "Hank's dad visits.", "still": "/ha.jpg"},
                              "6": {"name": "Naked Ambition", "overview": "", "still": ""}}
    assert calls == ["/tv/2122/season/5"]                       # only the id and season go out
    later = 1000 + artwork.SEASON_REFRESH + 1
    artwork.season_episodes("k1", 5, api_key="key", get=get, now=lambda: later)
    assert len(calls) == 2                                      # refreshed after a month


def test_no_key_or_no_match_means_no_request(meta_dir):
    get = mock.Mock()
    artwork._save_meta_entry("k2", {"tmdb_checked": True})       # TMDB had no match
    assert artwork.season_episodes("k2", 1, api_key="key", get=get) == {}
    assert artwork.season_episodes("k2", 1, api_key="", get=get) == {}
    assert artwork.season_episodes("k2", None, api_key="key", get=get) == {}
    get.assert_not_called()


def test_offline_keeps_last_names_and_misses_wait(meta_dir):
    artwork._save_meta_entry("k3", {"tmdb_id": 7})
    def broken(*a):
        raise OSError("offline")
    assert artwork.season_episodes("k3", 1, api_key="key", get=broken, now=lambda: 0) == {}
    get = mock.Mock(return_value=SEASON5)
    assert artwork.season_episodes("k3", 1, api_key="key", get=get, now=lambda: 10) == {}
    get.assert_not_called()                                     # a miss waits MISS_RETRY
    artwork.season_episodes("k3", 1, api_key="key", get=get, now=lambda: artwork.MISS_RETRY + 1)
    assert get.call_count == 1
    stale = artwork.MISS_RETRY + 1 + artwork.SEASON_REFRESH + 1
    assert artwork.season_episodes("k3", 1, api_key="key", get=broken, now=lambda: stale)["5"]["name"] == "High Anxiety"


def test_show_detail_fills_names_only_where_missing(meta_dir, monkeypatch):
    monkeypatch.setattr(artwork, "tmdb_key", lambda: "key")
    monkeypatch.setattr(artwork, "season_episodes", lambda key, season: {
        "5": {"name": "High Anxiety", "overview": "Hank's dad visits."},
        "6": {"name": "Naked Ambition", "overview": ""}} if season == 5 else {})
    data = {"seasons": [
        {"season": 5, "episodes": [
            {"path": "/a", "label": "S05E05", "title": "", "episode": 5},
            {"path": "/b", "label": "S05E06", "title": "My Own Title", "episode": 6}]},
        {"season": 1, "episodes": [{"path": "/c", "label": "Romance Dawn 01", "title": "Romance Dawn 01",
                                    "episode": 1, "arc": "Romance Dawn"}]}],
        "next": {"path": "/a", "title": ""}}
    webremote._episode_names("k", data)
    eps = data["seasons"][0]["episodes"]
    assert eps[0]["title"] == "High Anxiety" and eps[0]["overview"] == "Hank's dad visits."
    assert eps[1]["title"] == "My Own Title"                     # the file's own name wins
    assert data["seasons"][1]["episodes"][0]["title"] == "Romance Dawn 01"   # arcs untouched
    assert data["next"]["title"] == "High Anxiety"


def test_no_key_leaves_the_show_alone(monkeypatch):
    monkeypatch.setattr(artwork, "tmdb_key", lambda: "")
    monkeypatch.setattr(artwork, "season_episodes", mock.Mock())
    data = {"seasons": [{"season": 1, "episodes": [{"path": "/a", "label": "S01E01", "title": "", "episode": 1}]}]}
    webremote._episode_names("k", data)
    artwork.season_episodes.assert_not_called()
