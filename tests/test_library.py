"""Library grouping, name parsing, next-up progress, artwork and API."""
import json
import os
import urllib.error
import urllib.request
from unittest import mock

import pytest

from vizgui import artwork, config, library as L, webremote


def touch(root, rel, size=1):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    return str(p)


# ── name parsing ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("name,title,year", [
    ("Archer 2009 Seasons 1 to 14 Complete 1080p WEB x264 [i_c]", "Archer", 2009),
    ("Family Guy - Seasons 1 to 20", "Family Guy", None),
    ("Office.Space.1999.2160p.WEBRip.3500MB.DDP5.1.x264-GalaxyRG[TGx]", "Office Space", 1999),
    ("The Big Lebowski (1998) (1080p BluRay x265 HEVC 10bit HDR AAC 7.1 afm72)", "The Big Lebowski", 1998),
    ("The Naked Gun [2025] 1080p HDCAM x264 DUAL AC3 Buckfast", "The Naked Gun", 2025),
    ("One.Piece.EP1167.1080p.TVER.WEB-DL.JPN.AAC2.0.H.264-ToonsHub.mkv", "One Piece", None),
    ("1917.2019.1080p.mkv", "1917", 2019),
    ("king_of_the_hill", "King Of The Hill", None),
    ("www.UIndex.org    -    Rick.and.Morty.S09E05.1080p.WEB.h264-EDITH", "Rick and Morty", None),
])
def test_clean_title(name, title, year):
    assert L.clean_title(name) == (title, year)


@pytest.mark.parametrize("name,season,episode,title", [
    ("Family Guy - S01E01 - Death Has A Shadow.mkv", 1, 1, "Death Has A Shadow"),
    ("It's Always Sunny in Philadelphia - 1x02 - Charlie Wants an Abortion.mkv", 1, 2, "Charlie Wants an Abortion"),
    ("King.of.the.Hill.S04E16.1080p.WEBRip.x265-KONTRAST.mkv", 4, 16, ""),
    ("Show.S01E01E02.Double.720p.mkv", 1, 1, "Double"),
    ("One.Piece.EP1167.1080p.mkv", None, 1167, ""),
    ("Movie.2160p.x265.mkv", None, None, ""),
])
def test_parse_episode(name, season, episode, title):
    s, e, rest = L.parse_episode(name)
    assert (s, e) == (season, episode)
    assert L.episode_title(rest) == title


@pytest.mark.parametrize("name,season", [
    ("Season 01", 1), ("Season 12", 12), ("S09", 9), ("Specials", 0),
    ("King.of.the.Hill.S04.1080p.WEBRip.x265-KONTRAST", 4), ("Extras", None),
])
def test_season_from_dir(name, season):
    assert L.season_from_dir(name) == season


# ── grouping ──────────────────────────────────────────────────────────────

@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    touch(root, "TV/Show A 2010 Complete/Season 2/Show A - S02E01 - Two One.mkv")
    touch(root, "TV/Show A 2010 Complete/Season 1/Show A - S01E02 - One Two.mkv")
    touch(root, "TV/Show A 2010 Complete/Season 1/Show A - S01E01 - One One.mkv")
    touch(root, "TV/Show A 2010 Complete/Season 1/Show A - S00E01 - Special.mkv")
    touch(root, "TV/Show A 2010 Complete/Extras/Bloopers.mkv")
    touch(root, "TV/Show A 2010 Complete/Season 1/show.a.s01e02.sample.mkv")
    touch(root, "TV/Show.A.S03E01.720p.mkv")                   # loose -> merged
    touch(root, "TV/Other.Show.EP12.1080p.mkv")                 # loose -> own show
    touch(root, "TV/Arc Show/[Grp][10-12] Arc 02 [1080p].mp4")  # no numbers
    touch(root, "TV/Arc Show/[Grp][1-3] Arc 01 [1080p].mp4")
    touch(root, "Movies/Big Movie (1999) [1080p]/Big.Movie.1999.1080p.mkv", 50)
    touch(root, "Movies/Big Movie (1999) [1080p]/Featurette.mkv", 5)
    touch(root, "Movies/Loose.Film.2004.mp4")
    touch(root, "Solo Film 2001/Solo.Film.2001.mkv")
    touch(root, "music/song.mp3")
    return str(root)


def test_scan_groups_shows_and_movies(media):
    shows, movies = L.scan_source(0, media)
    by = {s["title"]: s for s in shows.values()}
    assert set(by) == {"Show A", "Other Show", "Arc Show"}
    a = by["Show A"]
    assert a["year"] == 2010
    assert [L._label(e) for e in a["episodes"]] == [
        "S01E01", "S01E02", "S02E01", "S03E01", "S00E01"]          # specials last
    assert by["Other Show"]["episodes"][0]["episode"] == 12
    assert [e["title"] for e in by["Arc Show"]["episodes"]] == ["Arc 01", "Arc 02"]
    titles = {m["title"]: m for m in movies.values()}
    assert set(titles) == {"Big Movie", "Loose Film", "Solo Film"}
    assert titles["Big Movie"]["path"].endswith("Big.Movie.1999.1080p.mkv")
    assert all(len(k) == 16 for k in list(shows) + list(movies))


def test_keys_stable_across_scans(media):
    first = L.scan_source(0, media)
    second = L.scan_source(0, media)
    assert set(first[0]) == set(second[0]) and set(first[1]) == set(second[1])


# ── progress ──────────────────────────────────────────────────────────────

def show_with(eps):
    return {"key": "k" * 16, "title": "S", "year": None, "src": 0, "folder": "/",
            "episodes": [{"path": f"/s/{p}", "season": s, "episode": e, "title": "",
                          "rel": p} for p, s, e in eps]}


EPS = [("a", 1, 1), ("b", 1, 2), ("c", 2, 1), ("sp", 0, 1)]


def h(pos, dur, ts, finished=False):
    return {"pos": pos, "dur": dur, "ts": ts, "finished": finished}


def test_progress_new_skips_specials():
    _, p = L.show_progress(show_with([("sp", 0, 1)] + EPS[:3]), {})
    assert p["state"] == "new" and p["next"]["path"] == "/s/a"


def test_progress_resumes_unfinished_latest():
    _, p = L.show_progress(show_with(EPS), {"/s/a": h(1400, 1400, 1, True),
                                            "/s/b": h(300, 1400, 2)})
    assert p["state"] == "watching" and p["next"]["path"] == "/s/b"
    assert p["next"]["pos"] == 300 and p["watched"] == 1


def test_progress_moves_to_next_after_finished_even_across_seasons():
    _, p = L.show_progress(show_with(EPS), {"/s/b": h(1400, 1400, 5, True),
                                            "/s/a": h(100, 1400, 1)})
    assert p["next"]["path"] == "/s/c"


def test_progress_done_after_last_main_episode():
    _, p = L.show_progress(show_with(EPS), {"/s/c": h(1400, 1400, 9, True)})
    assert p["state"] == "done" and p["next"] is None


def test_progress_after_special_returns_to_first_unfinished():
    hist = {"/s/a": h(1400, 1400, 1, True), "/s/sp": h(900, 900, 5, True)}
    _, p = L.show_progress(show_with(EPS), hist)
    assert p["next"]["path"] == "/s/b"


def test_overview_continue_and_movies(media):
    shows, movies = L.scan_source(0, media)
    a = next(s for s in shows.values() if s["title"] == "Show A")
    movie = next(m for m in movies.values() if m["title"] == "Loose Film")
    hist = {a["episodes"][0]["path"]: h(1400, 1400, 10, True),
            movie["path"]: h(600, 6000, 20)}
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=lambda: hist)
    o = lib.overview()
    assert [c["title"] for c in o["continue"]] == ["Loose Film", "Show A"]
    assert o["continue"][1]["next"]["label"] == "S01E02"
    detail = lib.show(a["key"])
    assert detail["ok"] and [s["label"] for s in detail["seasons"]] == [
        "Season 1", "Season 2", "Season 3", "Specials"]
    assert detail["seasons"][0]["watched"] == 1


def test_library_caches_until_ttl_or_refresh(media):
    now = [0.0]
    calls = []

    def resolve(s):
        calls.append(1)
        return s["path"]
    lib = L.Library(sources=lambda: [{"path": media}], resolve=resolve,
                    load_history=dict, clock=lambda: now[0], ttl=60)
    lib.overview(); lib.overview()
    assert len(calls) == 1
    now[0] = 61
    lib.overview()
    assert len(calls) == 2
    lib.overview(refresh=True)
    assert len(calls) == 3


def test_unavailable_source_reported(tmp_path):
    def bad(_):
        raise OSError("down")
    lib = L.Library(sources=lambda: [{"name": "NAS"}], resolve=bad, load_history=dict)
    o = lib.overview()
    assert o["errors"] == [{"src": 0, "name": "NAS", "error": "Source is not available"}]


# ── artwork ───────────────────────────────────────────────────────────────

@pytest.fixture
def art_dirs(tmp_path):
    with mock.patch.object(artwork, "POSTER_DIR", str(tmp_path / "posters")), \
         mock.patch.object(artwork, "ART_DIR", str(tmp_path)), \
         mock.patch.object(artwork, "META_PATH", str(tmp_path / "meta.json")), \
         mock.patch.object(artwork, "CONFIG_PATH", str(tmp_path / "none.json")):
        yield tmp_path


def item(tmp_path, **kw):
    return {"key": "0123456789abcdef", "kind": "show", "title": "Show", "year": 2001,
            "folder": str(tmp_path), "episodes": [{"path": str(tmp_path / "e.mkv")}], **kw}


def test_tmdb_poster_downloaded_and_cached(art_dirs):
    tmdb = mock.Mock(return_value={"id": 5, "name": "The Show", "overview": "o",
                                   "year": 2001, "poster": "/p.jpg"})

    def download(url, dest):
        assert url == artwork.TMDB_IMG + "/p.jpg"
        open(dest, "wb").write(b"img")
    with mock.patch.object(config, "CFG", {"library": {"tmdb_key": "k"}}):
        p = artwork.poster_path(item(art_dirs), tmdb=tmdb, download=download)
        assert open(p, "rb").read() == b"img"
        assert artwork.poster_path(item(art_dirs), tmdb=tmdb, download=download) == p
    tmdb.assert_called_once_with("show", "Show", 2001, "k")
    assert artwork.display_title({"key": "0123456789abcdef", "title": "Show"}) == "The Show"


def test_no_key_uses_folder_image_then_frame(art_dirs):
    (art_dirs / "folder.jpg").write_bytes(b"local")
    tmdb = mock.Mock()
    with mock.patch.object(config, "CFG", {}):
        p = artwork.poster_path(item(art_dirs), tmdb=tmdb)
    assert open(p, "rb").read() == b"local"
    tmdb.assert_not_called()


def test_frame_fallback_and_miss_remembered(art_dirs, tmp_path):
    frame = mock.Mock(return_value=False)
    it = item(art_dirs, folder=str(tmp_path / "nowhere"))
    with mock.patch.object(config, "CFG", {}):
        assert artwork.poster_path(it, frame=frame, now=lambda: 100) is None
        assert artwork.poster_path(it, frame=frame, now=lambda: 200) is None
    frame.assert_called_once()
    artwork.forget_misses()
    with mock.patch.object(config, "CFG", {}):
        artwork.poster_path(it, frame=frame, now=lambda: 300)
    assert frame.call_count == 2


def test_tmdb_network_error_is_retried(art_dirs):
    tmdb = mock.Mock(side_effect=OSError("offline"))
    it = item(art_dirs, folder=None, episodes=[])
    with mock.patch.object(config, "CFG", {"library": {"tmdb_key": "k"}}):
        artwork.poster_path(it, tmdb=tmdb, now=lambda: 1)
        artwork.forget_misses()
        artwork.poster_path(it, tmdb=tmdb, now=lambda: 2)
    assert tmdb.call_count == 2


def test_tmdb_lookup_prefers_year_and_v4_token():
    seen = []

    class Resp:
        def __init__(self, body):
            self.body = body
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return json.dumps(self.body).encode()

    def opener(req, timeout):
        seen.append(req)
        return Resp({"results": [{"id": 1, "title": "Big Movie", "release_date": "1999-03-01",
                                  "poster_path": "/x.jpg", "overview": ""}]})
    r = artwork.tmdb_lookup("movie", "Big Movie", 1999, "eyJtoken", opener=opener)
    assert r == {"id": 1, "name": "Big Movie", "overview": "", "year": 1999, "poster": "/x.jpg"}
    assert "year=1999" in seen[0].full_url and "api_key" not in seen[0].full_url
    assert seen[0].headers["Authorization"] == "Bearer eyJtoken"


# ── HTTP API ──────────────────────────────────────────────────────────────

@pytest.fixture
def lib_server(media, art_dirs):
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    with mock.patch.object(config, "CFG", {"web": {"token": "secret"}}), \
         mock.patch.object(webremote, "LIBRARY", lib):
        server = webremote.start_web_server(object(), 0)
        try:
            yield f"http://127.0.0.1:{server.server_port}", lib
        finally:
            server.shutdown()
            server.server_close()


def get(url, token="secret"):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"X-Viz-Token": token}), timeout=5)


def test_library_api_requires_token(lib_server):
    base, _ = lib_server
    for path in ("/api/library", "/api/library/show?key=0123456789abcdef", "/api/art?key=0123456789abcdef"):
        with pytest.raises(urllib.error.HTTPError) as err:
            get(base + path, token="wrong")
        assert err.value.code == 401


def test_library_api_overview_show_and_art(lib_server):
    base, _ = lib_server
    with get(base + "/api/library") as r:
        data = json.load(r)
    show = next(s for s in data["shows"] if s["title"] == "Show A")
    with get(base + "/api/library/show?key=" + show["key"]) as r:
        detail = json.load(r)
    assert detail["ok"] and detail["next"]["label"] == "S01E01"
    with mock.patch.object(artwork, "grab_frame", side_effect=lambda v, d: open(d, "wb").write(b"jpg") > 0), \
         mock.patch.object(config, "CFG", {"web": {"token": "secret"}}):
        with get(base + "/api/art?key=" + show["key"]) as r:
            assert r.headers["Content-Type"] == "image/jpeg" and r.read() == b"jpg"
    for bad in ("../../etc", "ffffffffffffffff"):
        with pytest.raises(urllib.error.HTTPError) as err:
            get(base + "/api/art?key=" + bad)
        assert err.value.code == 404


def test_cast_selected_plays_library_selection():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from vizgui.ui.library import LibraryView
    from vizgui.ui.mainwindow import MainWindow
    ep = {"path": "/m/S03E11.mkv", "pos": 300}
    item = Mock(); item.data.return_value = ep
    view = SimpleNamespace(stack=Mock(), _movie=None, episodes=Mock(), play_requested=Mock())
    view.stack.currentIndex.return_value = 1
    view.episodes.currentItem.return_value = item
    view._play_selected = lambda: LibraryView._play_selected(view)
    view._play_episode = lambda e: LibraryView._play_episode(view, e)
    assert LibraryView.play_current(view)
    view.play_requested.emit.assert_called_once_with("/m/S03E11.mkv", 300)
    view.stack.currentIndex.return_value = 0          # home page: nothing selected
    assert not LibraryView.play_current(view)
    win = SimpleNamespace(library=Mock(), media_stack=Mock(), _status=Mock())
    win.media_stack.currentWidget.return_value = win.library
    win.library.play_current.return_value = False
    MainWindow.cast_selected(win)
    win._status.assert_called_once()
