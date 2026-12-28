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
    ("[Erai-raws] One Piece - 1170 [1080p CR WEB-DL AVC AAC][D1BAE4C5].mkv", "One Piece", None),
    ("[shincaps] One Piece - 751 (FujiTWO 1440x1080 MPEG2 AAC).ts", "One Piece", None),
    ("[GyroSubs] One Piece 843 (BD 1080p 10-bit Opus) [5373698C].mkv", "One Piece", None),
    ("Rocky - 2 (1979).mkv", "Rocky - 2", 1979),
    ("Dune - 2021 [1080p].mkv", "Dune", 2021),
    ("[Group] Apollo 13 (1995) [1080p].mkv", "Apollo 13", 1995),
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
    # anime-style absolute numbers
    ("[Erai-raws] One Piece - 1170 [1080p CR WEB-DL AVC AAC][D1BAE4C5].mkv", None, 1170, ""),
    ("[shincaps] One Piece - 751 (FujiTWO 1440x1080 MPEG2 AAC).ts", None, 751, ""),
    ("[GyroSubs] One Piece 843 (BD 1080p 10-bit Opus) [5373698C].mkv", None, 843, ""),
    ("[SubsPlease] Frieren - 28 (1080p) [ABCD1234].mkv", None, 28, ""),
    ("Show - 05v2 (BD).mkv", None, 5, ""),
    ("One Piece - 1070 - The Big Fight [1080p].mkv", None, 1070, "The Big Fight"),
    ("[Sub] Show - 2021 [1080p].mkv", None, 2021, ""),         # after a group tag, even a year-like number
    # not episodes
    ("Rocky - 2 (1979).mkv", None, None, ""),                 # one digit, and a sequel's year
    ("Dune - 2021 [1080p].mkv", None, None, ""),              # a year, with no group tag
    ("[Group] Apollo 13 (1995) [1080p].mkv", None, None, ""), # a number in the title, then the year
    ("[YTS] Movie Title 1080p.mkv", None, None, ""),
    ("[One Pace][101-102] Reverse Mountain 01 [1080p][En Dub][09B484A1].mp4", None, None, ""),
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


@pytest.mark.parametrize("folder, videos, movies", [
    # a trilogy, as downloaded
    ("Some Tale Trilogy 1984-1994 REMASTERED 1080p BluRay", {
        "Some Tale 1984 EXTENDED 1080p.mkv": 220, "Some Tale II The Next Part 1990 1080p.mkv": 196,
        "Some Tale III 1994 1080p.mkv": 208, "Some Tale 1984 Sample.mkv": 4},
     [("Some Tale", 1984), ("Some Tale II The Next Part", 1990), ("Some Tale III", 1994)]),
    ("Boxer Collection", {"Boxer.mkv": 90, "Boxer II.mkv": 80, "Boxer III.mkv": 85, "Extras.mkv": 60},
     [("Boxer", None), ("Boxer II", None), ("Boxer III", None)]),
    ("Remakes", {"Big Ape 1933.mkv": 20, "Big Ape 1976.mkv": 80, "Big Ape 2005.mkv": 120},
     [("Big Ape", 1933), ("Big Ape", 1976), ("Big Ape", 2005)]),
    ("Two Films", {"First Film (1990)/film.mkv": 80, "Second Film (1995)/film.mkv": 80},
     [("First Film", 1990), ("Second Film", 1995)]),
    ("Saga 2010-2011", {"Saga Part 1 2010.mkv": 80, "Saga Part 2 2011.mkv": 90},
     [("Saga Part 1", 2010), ("Saga Part 2", 2011)]),
    # one movie and what came with it
    ("Film (1999)", {"Film.1999.CD1.avi": 70, "Film.1999.CD2.avi": 69}, [("Film", 1999)]),
    ("Old Film", {"Old Film CD1.avi": 70, "Old Film CD2.avi": 69}, [("Old Film", None)]),
    ("Film (1982)", {"Film Final Cut.mkv": 90, "Film Workprint.mkv": 80}, [("Film", 1982)]),
    ("Film (1982) [1080p]", {"Film 1982 Theatrical.mkv": 90, "Film 1982 Director's Cut.mkv": 95},
     [("Film", 1982)]),
    ("Film 2004", {"Film 2004.mkv": 90, "Making of Film 2003.mkv": 40, "Old Short 1987.mkv": 3,
                   "Film-trailer.mkv": 1, "ETRG.mp4": 1}, [("Film", 2004)]),
    ("Disc", {"BDMV/STREAM/00001.m2ts": 90, "BDMV/STREAM/00002.m2ts": 80}, [("Disc", None)]),
    ("Ripped", {"title_t00.mkv": 90, "title_t01.mkv": 80}, [("Ripped", None)]),
])
def test_a_movie_folder_with_several_movies(tmp_path, folder, videos, movies):
    for name, size in videos.items():
        touch(tmp_path, f"Movies/{folder}/{name}", size)
    shows, found = L.scan_source(0, str(tmp_path))
    assert not shows
    assert sorted((m["title"], m["year"] or 0) for m in found.values()) == sorted(
        (t, y or 0) for t, y in movies)
    assert len({m["path"] for m in found.values()}) == len(movies)


def test_movies_that_share_a_folder_do_not_share_its_poster(tmp_path, monkeypatch):
    for name in ("One Film 1990.mkv", "Two Film 1995.mkv", "Sub/Three Film 1999.mkv"):
        touch(tmp_path, f"Movies/Set/{name}", 80)
    touch(tmp_path, "Movies/Set/poster.jpg", 7)
    touch(tmp_path, "Movies/Set/Sub/poster.jpg", 9)
    (tmp_path / "Movies/Set/One Film 1990.nfo").write_text(
        "<movie><title>One Film: Its Real Name</title></movie>")
    from vizgui import artwork
    monkeypatch.setattr(artwork, "POSTER_DIR", str(tmp_path / "posters"))
    monkeypatch.setattr(artwork, "tmdb_key", lambda: "")
    _, found = L.scan_source(0, str(tmp_path))
    by = {m["title"]: m for m in found.values()}
    assert by["One Film"]["nfo"]["title"] == "One Film: Its Real Name" and "nfo" not in by["Two Film"]
    pictures = {t: artwork.poster_path(m, frame=lambda video, dest: False) for t, m in by.items()}
    assert pictures["One Film"] is None and pictures["Two Film"] is None
    assert os.path.getsize(pictures["Three Film"]) == 9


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
    calls, jobs = [], []

    def resolve(s):
        calls.append(1)
        return s["path"]
    lib = L.Library(sources=lambda: [{"path": media}], resolve=resolve,
                    load_history=dict, clock=lambda: now[0], ttl=60, spawn=jobs.append)
    lib.overview(); lib.overview()
    assert len(calls) == 1 and not jobs
    now[0] = 61
    o = lib.overview()                        # stale: answered now, rescanned behind
    assert len(calls) == 1 and o["shows"] and o["scanning"] is True
    lib.overview()
    assert len(jobs) == 1                     # one background rescan at a time
    jobs.pop()()
    assert len(calls) == 2 and lib.overview()["scanning"] is False
    # An explicit refresh with a library already loaded rescans in the
    # background (it used to block: minutes on a big NAS, with Rescan greyed
    # out). It is still a real rescan, just answered from the current scan.
    o = lib.overview(refresh=True)
    assert len(calls) == 2 and o["scanning"] is True and len(jobs) == 1
    jobs.pop()()
    assert len(calls) == 3


def test_background_rescan_picks_up_new_files(media, tmp_path):
    now, jobs = [0.0], []
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict, clock=lambda: now[0], ttl=60, spawn=jobs.append)
    lib.overview()
    touch(tmp_path / "media", "Fresh Film 2024/Fresh.Film.2024.mkv")
    now[0] = 61
    assert "Fresh Film" not in {m["title"] for m in lib.overview()["movies"]}
    jobs.pop()()
    assert "Fresh Film" in {m["title"] for m in lib.overview()["movies"]}


def test_scan_cache_survives_restart(media, tmp_path):
    cache = str(tmp_path / "state" / "scan.json")
    srcs = [{"name": "NAS", "kind": "smb", "path": media,
             "smb": {"server": "nas", "share": "tv", "user": "wife",
                     "domain": "HOME", "password": "hunter2"}}]
    first = L.Library(sources=lambda: srcs, resolve=lambda s: s["path"],
                      load_history=dict, cache_path=cache)
    expected = first.overview()
    text = open(cache, encoding="utf-8").read()
    for secret in ("wife", "HOME", "hunter2"):
        assert secret not in text
    assert oct(os.stat(cache).st_mode & 0o777) == "0o600"

    calls, jobs = [], []

    def resolve(s):
        calls.append(1)
        return s["path"]
    second = L.Library(sources=lambda: srcs, resolve=resolve, load_history=dict,
                       cache_path=cache, spawn=jobs.append)
    o = second.overview()                     # instant, from disk
    assert not calls and o["scanning"] is True and len(jobs) == 1
    assert o["shows"] == expected["shows"] and o["movies"] == expected["movies"]
    assert second.show(expected["shows"][0]["key"])["ok"]
    jobs.pop()()
    assert len(calls) == 1 and second.overview()["scanning"] is False


def test_scan_cache_ignored_when_sources_change_or_corrupt(media, tmp_path):
    cache = tmp_path / "scan.json"
    L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
              load_history=dict, cache_path=str(cache)).overview()
    calls, jobs = [], []

    def resolve(s):
        calls.append(1)
        return s["path"]
    moved = L.Library(sources=lambda: [{"path": media, "name": "Renamed"}], resolve=resolve,
                      load_history=dict, cache_path=str(cache), spawn=jobs.append)
    moved.overview()
    assert len(calls) == 1 and not jobs       # different sources: scan now
    cache.write_text("{not json")
    broken = L.Library(sources=lambda: [{"path": media}], resolve=resolve,
                       load_history=dict, cache_path=str(cache), spawn=jobs.append)
    assert broken.overview()["shows"] and len(calls) == 2 and not jobs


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


# ── title overrides ───────────────────────────────────────────────────────

def lib_with(media, overrides):
    return L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                     load_history=dict, overrides=lambda: overrides)


def test_override_renames_and_survives_source_reorder(media):
    arc = os.path.join(os.path.realpath(media), "TV/Arc Show")
    lib = lib_with(media, {arc: {"title": "Arc Saga", "year": 2003}})
    shows = {s["title"]: s for s in lib.overview()["shows"]}
    assert "Arc Show" not in shows
    s = shows["Arc Saga"]
    assert s["year"] == 2003 and s["custom"] and s["members"] == [arc]
    assert lib.show(s["key"])["title"] == "Arc Saga"
    # The override is keyed by path, not source index.
    moved = L.Library(sources=lambda: [{"path": "/nonexistent"}, {"path": media}],
                      resolve=lambda s: s["path"], load_history=dict,
                      overrides=lambda: {arc: {"title": "Arc Saga"}})
    assert "Arc Saga" in {s["title"] for s in moved.overview()["shows"]}


def test_override_to_same_title_merges_shows(media):
    arc = os.path.join(os.path.realpath(media), "TV/Arc Show")
    lib = lib_with(media, {arc: {"title": "other show", "year": None}})
    shows = [s for s in lib.overview()["shows"] if L._norm(s["title"]) == "othershow"]
    assert len(shows) == 1                                  # Arc Show + Other Show EP12
    merged = shows[0]
    assert merged["total"] == 3 and len(merged["members"]) == 2
    absorbed = next(k for k, it in L.scan_source(0, os.path.realpath(media))[0].items()
                    if it["title"] == "Other Show")
    assert lib.item(absorbed)["key"] == merged["key"]       # old key still resolves
    assert sorted(lib.keys_for([arc])) == [merged["key"]]


def test_same_titles_without_override_stay_separate():
    items = {"a": {"key": "a", "kind": "show", "title": "X", "year": None, "oid": "/a",
                   "episodes": []},
             "b": {"key": "b", "kind": "show", "title": "X", "year": None, "oid": "/b",
                   "episodes": []}}
    view, alias = L.apply_overrides(items, {})
    assert set(view) == {"a", "b"} and not alias


@pytest.mark.parametrize("oids,title,year", [
    ([], "T", None), (["relative"], "T", None), (["/x"], "", None),
    (["/x"], "bad\ntitle", None), (["/x"], "T", "1999"), (["/x"], "T", 12),
])
def test_validate_override_rejects(oids, title, year):
    with pytest.raises(ValueError):
        L.validate_override(oids, title, year)


def test_set_override_writes_and_clears():
    cfg = {"library": {"tmdb_key": "k"}}
    L.set_override(cfg, ["/a", "/b"], "T", 2000)
    assert cfg["library"]["overrides"] == {"/a": {"title": "T", "year": 2000},
                                           "/b": {"title": "T", "year": 2000}}
    assert cfg["library"]["tmdb_key"] == "k"
    L.set_override(cfg, ["/a"], None)
    assert list(cfg["library"]["overrides"]) == ["/b"]


def test_custom_title_beats_tmdb_name_and_forget_drops_art(art_dirs):
    artwork._save_meta_entry("0123456789abcdef", {"name": "Wrong Match", "tmdb_checked": True})
    os.makedirs(artwork.POSTER_DIR, exist_ok=True)
    poster = os.path.join(artwork.POSTER_DIR, "0123456789abcdef.jpg")
    open(poster, "wb").close()
    item = {"key": "0123456789abcdef", "title": "Mine"}
    assert artwork.display_title(item) == "Wrong Match"
    assert artwork.display_title({**item, "custom": True}) == "Mine"
    artwork.forget("0123456789abcdef")
    assert not os.path.exists(poster) and artwork.meta("0123456789abcdef") == {}


def test_local_provider_rename_saves_config_and_resets_art(media, tmp_path, monkeypatch):
    from vizgui.ui.library import LocalProvider
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    monkeypatch.setattr(L, "LIBRARY", lib)
    monkeypatch.setattr(config, "CFG", {"sources": [], "library": {}})
    saved, forgot = [], []
    monkeypatch.setattr(config, "save_config", lambda cfg: saved.append(cfg))
    monkeypatch.setattr(artwork, "forget", forgot.append)
    arc = os.path.join(os.path.realpath(media), "TV/Arc Show")
    assert LocalProvider().rename([arc], "Arc Saga", 2003) == {"ok": True}
    assert config.CFG["library"]["overrides"][arc] == {"title": "Arc Saga", "year": 2003}
    assert saved and forgot
    assert "Arc Saga" in {s["title"] for s in lib.overview()["shows"]}
    LocalProvider().rename([arc], None)
    assert config.CFG["library"]["overrides"] == {}


def test_shows_grid_always_shows_episode_count():
    from types import SimpleNamespace
    from vizgui.ui.library import LibraryView
    watching = {"kind": "show", "title": "KOTH", "state": "watching", "total": 124,
                "next": {"label": "S03E11"}}
    v = SimpleNamespace()
    assert LibraryView._tile_text(v, watching, "shows") == "KOTH\n124 episodes"
    assert LibraryView._tile_text(v, watching, "continue") == "KOTH\nS03E11"
    assert LibraryView._tile_text(v, {**watching, "state": "done", "total": 1}, "shows") == "KOTH\n1 episode"


def test_library_rescans_when_sources_change(media, tmp_path):
    other = tmp_path / "other"
    touch(other, "Solo Two 2002/Solo.Two.2002.mkv")
    srcs = [{"path": media}]
    lib = L.Library(sources=lambda: list(srcs), resolve=lambda s: s["path"],
                    load_history=dict, clock=lambda: 0)          # TTL never expires
    assert "Solo Two" not in {m["title"] for m in lib.overview()["movies"]}
    srcs.append({"path": str(other)})
    movies = {m["title"]: m for m in lib.overview()["movies"]}
    assert movies["Solo Two"]["src"] == 1


def test_web_library_lists_source_names(media):
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    with mock.patch.object(config, "CFG", {"sources": [{"name": "Tank", "path": media}]}), \
         mock.patch.object(webremote, "LIBRARY", lib):
        data = webremote.web_library()
        assert data["sources"] == [{"i": 0, "name": "Tank"}]
        show = webremote.web_library_show(data["shows"][0]["key"])
        assert show["source"] == "Tank"


def test_desktop_source_filter(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as UL
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(UL, "run_async", lambda fn, done=None: None)   # no art loads
    view = UL.LibraryView(mock.Mock())
    show = lambda k, src: {"key": k, "kind": "show", "title": k, "year": None, "src": src,
                           "state": "new", "total": 1, "next": None, "members": ["/" + k]}
    view.data = {"continue": [], "movies": [], "shows": [show("a", 0), show("b", 1)],
                 "sources": [{"i": 0, "name": "Tank"}, {"i": 1, "name": "NAS"}]}
    view._set_sources(view.data["sources"])
    assert [view.src_filter.itemText(i) for i in range(view.src_filter.count())] == [
        "All sources", "Tank", "NAS"]
    view._render()
    assert view.sections["shows"][1].count() == 2
    view.src_filter.setCurrentIndex(2)
    assert view.sections["shows"][1].count() == 1
    assert view.source_name(1) == "NAS"
    view._set_sources([{"i": 0, "name": "Tank"}])
    assert view.src_filter.itemText(0) == "Source: Tank" and view.src_filter.count() == 1
    view.deleteLater(); app.processEvents()


def test_sort_items_modes():
    items = [{"title": "Beta", "year": 2001, "added": 30, "last_ts": 0},
             {"title": "alpha", "year": None, "added": 10, "last_ts": 5},
             {"title": "Gamma 2", "year": 1999, "added": 20, "last_ts": 9},
             {"title": "Gamma 10", "year": 2001, "added": 0, "last_ts": 0}]
    t = lambda mode: [i["title"] for i in L.sort_items(items, mode)]
    assert t("title") == ["alpha", "Beta", "Gamma 2", "Gamma 10"]
    assert t("title_desc") == ["Gamma 10", "Gamma 2", "Beta", "alpha"]
    assert t("added") == ["Beta", "Gamma 2", "alpha", "Gamma 10"]
    assert t("watched") == ["Gamma 2", "alpha", "Beta", "Gamma 10"]
    assert t("year_desc") == ["Beta", "Gamma 10", "Gamma 2", "alpha"]   # no year last
    assert t("year") == ["Gamma 2", "Beta", "Gamma 10", "alpha"]
    assert t("bogus") == t("title")


def test_overview_reports_added_dates(media):
    newest = os.path.join(media, "TV/Arc Show/[Grp][1-3] Arc 01 [1080p].mp4")
    os.utime(newest, (2_000_000_000, 2_000_000_000))
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    data = lib.overview()
    arc = next(s for s in data["shows"] if s["title"] == "Arc Show")
    assert arc["added"] == 2_000_000_000
    assert all(m["added"] > 0 for m in data["movies"])
    assert L.sort_items(data["shows"], "added")[0]["title"] == "Arc Show"


def test_desktop_sort_box_sorts_and_saves(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as UL
    app = QApplication.instance() or QApplication([])
    saved = {}
    store = mock.Mock(value=lambda k, d=None: saved.get(k, d),
                      setValue=lambda k, v: saved.__setitem__(k, v))
    monkeypatch.setattr(UL, "QSettings", lambda *a: store)
    monkeypatch.setattr(UL, "run_async", lambda fn, done=None: None)
    view = UL.LibraryView(mock.Mock())
    show = lambda k: {"key": k, "kind": "show", "title": k, "year": None, "src": 0,
                      "state": "new", "total": 1, "next": None, "members": ["/" + k]}
    view.data = {"continue": [], "movies": [], "shows": [show("a"), show("b")], "sources": []}
    view._render()
    grid = view.sections["shows"][1]
    assert [grid.model().index(i).data(UL.KEY_ROLE) for i in range(2)] == ["a", "b"]
    view.sort_box.setCurrentIndex(view.sort_box.findData("title_desc"))
    assert [grid.model().index(i).data(UL.KEY_ROLE) for i in range(2)] == ["b", "a"]
    assert saved["sort"] == "title_desc"
    view.deleteLater(); app.processEvents()


def test_library_view_reloads_after_background_scan(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as ui_library
    app = QApplication.instance() or QApplication([])
    answers = [{"ok": True, "continue": [], "shows": [], "movies": [], "errors": [],
                "scanning": True},
               {"ok": True, "continue": [], "shows": [], "movies": [], "errors": [],
                "scanning": False}]
    calls = []

    class Provider:
        def overview(self, refresh=False):
            calls.append(refresh)
            return answers[min(len(calls), len(answers)) - 1]

    timers = []
    monkeypatch.setattr(ui_library, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(ui_library.QTimer, "singleShot",
                        lambda ms, *ctx_fn: timers.append((ms, ctx_fn[-1])))
    view = ui_library.LibraryView(Provider())
    view.load()
    assert calls == [False] and len(timers) == 1
    timers.pop()[1]()
    assert calls == [False, False] and not timers      # scan done: stop polling
    view.load()
    timers.clear()
    answers.append(answers[0])
    view.load(); view.load()                           # a newer load supersedes the poll
    stale = timers.pop(0)[1]
    stale()
    assert len(calls) == 5
    view.deleteLater(); app.processEvents()


def test_big_library_grid_only_draws_and_fetches_what_is_on_screen(monkeypatch):
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as UL
    app = QApplication.instance() or QApplication([])
    fetches = []
    monkeypatch.setattr(UL, "run_async", lambda fn, done=None: fetches.append((fn, done)))
    view = UL.LibraryView(mock.Mock())
    view.resize(1000, 700); view.show()
    movies = [{"key": f"m{i}", "kind": "movie", "title": f"Movie {i}", "year": 2000,
               "src": 0, "pos": 0, "dur": 0, "finished": False, "added": i, "last_ts": 0}
              for i in range(5000)]
    view.data = {"continue": [], "shows": [], "movies": movies, "sources": []}
    view._render(); app.processEvents()
    grid = view.sections["movies"][1]
    assert grid.count() == 5000
    asked = len(fetches) + len(view._art_queue)
    assert 0 < asked < 200                        # the visible tiles, not all 5000
    assert len(view._tiles) < 200
    # A poster arriving is cropped to tile size and repaints its tile.
    from PySide6.QtCore import QBuffer, QByteArray
    art = QPixmap(600, 900); art.fill(QColor("red"))
    buf = QByteArray(); b = QBuffer(buf); b.open(QBuffer.WriteOnly); art.save(b, "PNG")
    asked_for = []
    view.provider.art.side_effect = lambda k: asked_for.append(k) or bytes(buf)
    changed = []
    grid.model().dataChanged.connect(lambda a, *_: changed.append(a.data(UL.KEY_ROLE)))
    fn, done = fetches[0]
    done(fn())
    key = asked_for[0]
    assert view._art[key].size() == UL.POSTER and changed == [key]
    # Scrolling far past thousands of tiles keeps the queue bounded.
    for i in range(1000):
        view._want_art(f"x{i}")
    assert len(view._art_queue) <= UL.ART_QUEUE
    # Searching re-renders without rebuilding thousands of widgets.
    view.search.setText("movie 49"); view._render()
    assert grid.count() == sum("49" in str(i) for i in range(5000))
    view.deleteLater(); app.processEvents()


# ── episode order for Next/Previous ─────────────────────────────────────────

@pytest.fixture
def folder_per_episode(tmp_path):
    """One folder per episode, as many downloads come (South Park S28)."""
    root = tmp_path / "media"
    sp = "TV/South Park/"
    paths = {
        "s27e10": touch(root, sp + "South.Park.S27E10.1080p.x265-ELiTE/South.Park.S27E10.1080p.x265-ELiTE.mkv"),
        "s28e01": touch(root, sp + "South.Park.S28E01.1080p.x265-ELiTE/South.Park.S28E01.1080p.x265-ELiTE.mkv"),
        "s28e02": touch(root, sp + "South.Park.S28E02.1080p.x265-ELiTE/South.Park.S28E02.1080p.x265-ELiTE.mkv", 20),
        "s28e02b": touch(root, sp + "South.Park.S28E02.720p.WEB-OTHER/south.park.s28e02.720p.mkv", 5),
        "s28e03": touch(root, sp + "South.Park.S28E03.1080p.x265-ELiTE/South.Park.S28E03.1080p.x265-ELiTE.mkv"),
        "s00e45": touch(root, sp + "South.Park.S00E45.The.Streaming.Wars/South.Park.S00E45.mkv"),
        "s00e46": touch(root, sp + "South.Park.S00E46.Streaming.Wars.2/South.Park.S00E46.mkv"),
        "other": touch(root, "TV/Other Show/Other.Show.S01E01.mkv"),
        "movie": touch(root, "Movies/Loose.Film.2004.mp4"),
    }
    lib = L.Library(sources=lambda: [{"path": str(root)}], resolve=lambda s: s["path"],
                    load_history=dict, overrides=dict)
    lib.scan()
    return lib, paths


def test_episode_order_follows_the_show_across_folders(folder_per_episode):
    lib, p = folder_per_episode
    assert lib.episode_order(p["s28e01"]) == [p["s27e10"], p["s28e01"], p["s28e02"], p["s28e03"]]


def test_episode_order_drops_other_copies_of_an_episode(folder_per_episode):
    """Next goes to the largest copy of the next episode; the copy playing
    stays for its own number."""
    lib, p = folder_per_episode
    order = lib.episode_order(p["s28e02b"])       # playing the other release
    assert p["s28e02b"] in order and p["s28e02"] not in order
    assert order.index(p["s28e03"]) == order.index(p["s28e02b"]) + 1


def test_specials_are_their_own_sequence(folder_per_episode):
    lib, p = folder_per_episode
    assert lib.episode_order(p["s00e45"]) == [p["s00e45"], p["s00e46"]]
    assert p["s00e45"] not in lib.episode_order(p["s28e03"])


def test_episode_order_is_none_outside_a_show(folder_per_episode, tmp_path):
    lib, p = folder_per_episode
    assert lib.episode_order(p["movie"]) is None
    assert lib.episode_order(str(tmp_path / "elsewhere" / "x.mkv")) is None
    assert lib.episode_order(p["other"]) == [p["other"]]


def test_episode_order_never_starts_a_scan():
    def no_sources():
        raise AssertionError("episode_order started a scan")

    lib = L.Library(sources=no_sources, resolve=lambda s: s["path"], load_history=dict,
                    overrides=dict)
    assert lib.episode_order("/m/Show/Show.S01E01.mkv") is None


# ── arc-named fan edits (One Pace) ─────────────────────────────────────────

ARC_FILES = [
    "[One Pace][1] Romance Dawn 01 [1080p][En Dub][44DFDE68].mp4",
    "[One Pace][3-5] Romance Dawn 03 [1080p][En Dub][D326C4B7].mp4",
    "[One Pace][2] Romance Dawn 02 [1080p][En Dub][7C18F17A].mp4",
    "[One Pace][69-71] Arlong Park 01 [1080p][En Dub][4D9A1C0A].mp4",
    "[One Pace][79-81] Arlong Park 02 Extended [1080p][En Dub][0326DF53].mp4",
    "[One Pace][42,22] Gaimon 01 [1080p][9269F40F].mkv",
    "[One Pace][140-141, 145-148] Drum Island 01 [720p][En Dub][A88904FD].mp4",
]


def arc_eps(names, folder="/tv/1p"):
    return [{"path": f"{folder}/{n}", "season": None, "episode": None, "title": n,
             "rel": n, "mtime": 0} for n in names]


def test_arc_named_episodes_become_seasons_in_story_order():
    eps = L.arc_seasons(arc_eps(ARC_FILES))
    order = [(e["arc"], e["season"], e["episode"]) for e in eps]
    assert order == [("Romance Dawn", 1, 1), ("Romance Dawn", 1, 2), ("Romance Dawn", 1, 3),
                     ("Gaimon", 2, 1), ("Arlong Park", 3, 1), ("Arlong Park", 3, 2),
                     ("Drum Island", 4, 1)]
    labels = [s["label"] for s in L._seasons([dict(e, finished=False) for e in eps])]
    assert labels == ["Romance Dawn", "Gaimon", "Arlong Park", "Drum Island"]
    assert L._label(eps[0]) == "Romance Dawn 01"


def test_arcs_follow_real_seasons_and_leave_numbered_episodes_alone():
    eps = arc_eps(ARC_FILES[:2]) + [{"path": "/tv/1p/One.Piece.S01E05.mkv", "season": 1, "episode": 5,
                                     "title": "", "rel": "x", "mtime": 0}]
    out = L.arc_seasons(eps)
    real = next(e for e in out if "arc" not in e)
    assert (real["season"], real["episode"]) == (1, 5)
    assert {e["season"] for e in out if e.get("arc")} == {2}


def test_one_arc_file_or_ordinary_names_are_unchanged():
    single = arc_eps(ARC_FILES[:1])
    assert L.arc_seasons(single) is single
    plain = arc_eps(["Bloopers.mkv", "Making of.mkv"])
    assert L.arc_seasons(plain) is plain


def test_library_show_and_next_episode_use_arcs(tmp_path):
    folder = tmp_path / "TV" / "One Pace"
    for n in ARC_FILES:
        touch(tmp_path, "TV/One Pace/" + n)
    lib = L.Library(sources=lambda: [{"path": str(tmp_path)}], resolve=lambda s: s["path"],
                    load_history=dict)
    show = next(s for s in lib.overview()["shows"] if s["title"] == "One Pace")
    detail = lib.show(show["key"])
    assert [s["label"] for s in detail["seasons"]][:2] == ["Romance Dawn", "Gaimon"]
    assert detail["next"]["label"] == "Romance Dawn 01"
    order = lib.episode_order(str(folder / ARC_FILES[1]))       # Romance Dawn 03
    names = [os.path.basename(p) for p in order]
    i = names.index(ARC_FILES[1])
    assert names[i + 1] == ARC_FILES[5]                          # Next: Gaimon 01, the next arc


def test_unnumbered_files_beside_seasons_are_specials():
    def e(season, episode, name):
        return {"path": f"/tv/fg/{name}", "season": season, "episode": episode, "finished": False}
    labels = lambda eps: [s["label"] for s in L._seasons(eps)]
    assert labels([e(1, 1, "a"), e(None, None, "Blue Harvest.mkv")]) == ["Season 1", "Specials"]
    # numbered but seasonless (One Piece EP1167 merged into One Pace): not a special
    assert labels([e(1, 1, "a"), e(None, 1167, "One.Piece.EP1167.mkv")]) == ["Season 1", "Other"]
    # a real Specials season already exists: the one-offs join it, after its episodes
    merged = L._seasons([e(0, 1, "s"), e(1, 1, "a"), e(None, None, "x")])
    assert [g["label"] for g in merged] == ["Season 1", "Specials"]
    assert [x["path"] for x in merged[1]["episodes"]] == ["/tv/fg/s", "/tv/fg/x"]
    assert merged[1]["total"] == 2
    assert labels([e(None, None, "only.mkv")]) == ["Episodes"]
    assert labels([e(0, 1, "s"), e(None, None, "x")]) == ["Specials"]       # never two "Specials"


def test_show_detail_says_where_its_folder_is(media):
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"], load_history=dict)
    with mock.patch.object(config, "CFG", {"sources": [{"path": media}]}), \
         mock.patch.object(webremote, "LIBRARY", lib), \
         mock.patch.object(webremote, "source_path", lambda s: s["path"]):
        show = next(s for s in webremote.web_library()["shows"] if s["title"] == "Show A")
        detail = webremote.web_library_show(show["key"])
    assert detail["folder_rel"] == os.path.join("TV", "Show A 2010 Complete")


def test_movie_detail_api(lib_server):
    base, _ = lib_server
    with get(base + "/api/library") as r:
        movie = next(m for m in json.load(r)["movies"] if m["title"] == "Big Movie")
    with mock.patch.object(webremote, "_media_facts", lambda path: {"duration": 6000}):
        with get(base + "/api/library/movie?key=" + movie["key"]) as r:
            detail = json.load(r)
    assert detail["ok"] and detail["title"] == "Big Movie" and detail["year"] == 1999
    assert detail["file"] == "Big.Movie.1999.1080p.mkv" and detail["size"] == 50
    assert detail["media"] == {"duration": 6000}
    for bad in ("../../etc", "ffffffffffffffff"):
        with get(base + "/api/library/movie?key=" + bad) as r:
            assert json.load(r)["ok"] is False
    with pytest.raises(urllib.error.HTTPError) as err:
        get(base + "/api/library/movie?key=" + movie["key"], token="wrong")
    assert err.value.code == 401


def test_absolute_numbered_episodes_play_in_order(tmp_path):
    """Release groups name the same show differently; the episodes still
    form one show, in episode order rather than group-name order."""
    for name in ("[shincaps] One Piece - 751 (FujiTWO 1440x1080 MPEG2 AAC).ts",
                 "[Erai-raws] One Piece - 1170 [1080p CR WEB-DL AVC AAC][D1BAE4C5].mkv",
                 "[GyroSubs] One Piece 843 (BD 1080p 10-bit Opus) [5373698C].mkv",
                 "[NanakoRaws] One Piece - 1000 (BS8 TV 1080p HEVC AAC).mkv"):
        touch(tmp_path, f"TV/One Piece/{name}")
    touch(tmp_path, "TV/[Naruto-Kun.Hu] One Piece - 1172 [1080p].mkv")   # loose beside it
    shows, movies = L.scan_source(0, str(tmp_path))
    assert not movies and len(shows) == 1
    (show,) = shows.values()
    assert show["title"] == "One Piece"
    assert [e["episode"] for e in show["episodes"]] == [751, 843, 1000, 1170, 1172]
    assert L._label(show["episodes"][0]) == "Episode 751"
