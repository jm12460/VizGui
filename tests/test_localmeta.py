""".nfo files and embedded description tags: read with no network."""
import os
import time
from unittest import mock

import pytest

from vizgui import artwork, config, library as L, localmeta, probe, webremote


def write(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return str(p)


@pytest.fixture(autouse=True)
def no_art_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(artwork, "ART_DIR", str(tmp_path / "art"))
    monkeypatch.setattr(artwork, "META_PATH", str(tmp_path / "art" / "meta.json"))


# ── reading one file ──────────────────────────────────────────────────────

def test_kodi_tvshow_nfo(tmp_path):
    p = write(tmp_path, "tvshow.nfo", """<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>
<tvshow>
    <title>King of the Hill</title>
    <plot>Hank Hill sells propane
and propane accessories.</plot>
    <premiered>1997-01-12</premiered>
</tvshow>""")
    assert localmeta.read_nfo(p, "tvshow") == {
        "title": "King of the Hill", "year": 1997,
        "plot": "Hank Hill sells propane\nand propane accessories."}


def test_variants_in_the_wild(tmp_path):
    # no declaration, a trailing link line, a BOM
    p = write(tmp_path, "a.nfo", "\ufeff<movie><title>Office Space</title><year>1999</year>"
                                 "<outline>Work is bad.</outline></movie>\n"
                                 "https://www.themoviedb.org/movie/1542\n")
    assert localmeta.read_nfo(p, "movie") == {"title": "Office Space", "year": 1999,
                                              "plot": "Work is bad."}
    # two episodes in one file: the first one counts
    p = write(tmp_path, "b.nfo", "<episodedetails><title>Part 1</title></episodedetails>"
                                 "<episodedetails><title>Part 2</title></episodedetails>")
    assert localmeta.read_nfo(p, "episodedetails") == {"title": "Part 1"}


@pytest.mark.parametrize("text", [
    "https://www.imdb.com/title/tt0151804/",            # a link-only .nfo
    "<tvshow><title>Wrong kind</title></tvshow>",        # not the block asked for
    "<movie><title>Broken</movie>",                      # bad XML
    "<movie><title></title><plot>  </plot></movie>",     # nothing in it
])
def test_unusable_files_give_nothing(tmp_path, text):
    assert localmeta.read_nfo(write(tmp_path, "x.nfo", text), "movie") == {}


def test_missing_or_huge_file_gives_nothing(tmp_path):
    assert localmeta.read_nfo(str(tmp_path / "none.nfo"), "movie") == {}
    big = write(tmp_path, "big.nfo", "<movie><title>x</title><plot>"
                + "y" * (localmeta.NFO_MAX + 1) + "</plot></movie>")
    assert localmeta.read_nfo(big, "movie") == {}


def test_entity_definitions_are_never_expanded(tmp_path):
    lol = "".join(f'<!ENTITY l{i} "&l{i - 1};&l{i - 1};&l{i - 1};&l{i - 1};">' for i in range(1, 12))
    p = write(tmp_path, "bomb.nfo", f'<!DOCTYPE movie [<!ENTITY l0 "lol">{lol}]>'
                                    "<movie><title>&l11;</title></movie>")
    started = time.monotonic()
    assert localmeta.read_nfo(p, "movie") == {}
    assert time.monotonic() - started < 1


def test_embedded_description_tag():
    data = {"format": {"tags": {"DESCRIPTION": "A man fights his own boredom at work."}}}
    assert localmeta.embedded_plot(data, "/m/Office.Space.mkv") == data["format"]["tags"]["DESCRIPTION"]
    for junk in ("Encoded by SomeGroup for www.example.org - enjoy the film",
                 "Office.Space.1999.1080p.BluRay.x264-GROUP",
                 "short"):
        assert localmeta.embedded_plot({"format": {"tags": {"comment": junk}}}, "") == ""
    assert localmeta.embedded_plot({}, "") == ""
    assert localmeta.embedded_plot({"format": {"tags": None}}, "") == ""


def test_probe_reports_the_description(monkeypatch):
    monkeypatch.setattr(probe, "_ffprobe_json", lambda path: {
        "format": {"tags": {"synopsis": "Three friends rob their employer, sort of."}}})
    assert probe.probe_with_profile("/m/x.mkv")["plot"] == "Three friends rob their employer, sort of."


# ── the library ───────────────────────────────────────────────────────────

@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    write(root, "TV/koth/tvshow.nfo",
          "<tvshow><title>King of the Hill</title><year>1997</year>"
          "<plot>Propane.</plot></tvshow>")
    write(root, "TV/koth/Season 1/koth.S01E01.mkv")
    write(root, "TV/koth/Season 1/koth.S01E01.NFO",
          "<episodedetails><title>Pilot</title><plot>Bobby is a boy.</plot></episodedetails>")
    write(root, "TV/koth/Season 1/koth.S01E02.mkv")
    write(root, "Movies/os/Office.Space.mkv")
    write(root, "Movies/os/movie.nfo",
          "<movie><title>Office Space</title><year>1999</year><plot>Work.</plot></movie>")
    write(root, "Movies/Loose.Film.mkv")
    write(root, "Movies/Loose.Film.nfo", "<movie><title>The Loose Film</title></movie>")
    write(root, "Movies/movie.nfo", "<movie><title>Not for loose files</title></movie>")
    write(root, "Movies/Other.Film.2003.mkv")
    return str(root)


def scan(media):
    shows, movies = L.scan_source(0, media)
    return ({s["title"]: s for s in shows.values()},
            {m["title"]: m for m in movies.values()})


def test_scan_reads_nfo_files(media):
    shows, movies = scan(media)
    koth = shows["Koth"]
    assert koth["nfo"] == {"title": "King of the Hill", "year": 1997, "plot": "Propane."}
    assert koth["year"] == 1997
    first, second = koth["episodes"]
    assert first["title"] == "Pilot" and first["overview"] == "Bobby is a boy."
    assert second["title"] == "" and "overview" not in second
    assert movies["Os"]["nfo"] == {"title": "Office Space", "year": 1999, "plot": "Work."}
    assert movies["Loose Film"]["nfo"] == {"title": "The Loose Film"}
    # a category folder's movie.nfo belongs to no loose file
    assert "nfo" not in movies["Other Film"] and movies["Other Film"]["year"] == 2003


def test_nfo_title_is_shown_and_searched(media):
    shows, _ = scan(media)
    koth = shows["Koth"]
    assert artwork.display_title(koth) == "King of the Hill"
    assert artwork.search_title(koth) == "King of the Hill"
    assert artwork.display_title({**koth, "title": "Mine", "custom": True}) == "Mine"


def test_nfo_title_beats_tmdb_name(media):
    shows, _ = scan(media)
    koth = shows["Koth"]
    with mock.patch.object(artwork, "_meta_snapshot", lambda: {koth["key"]: {"name": "KotH"}}):
        assert artwork.display_title(koth) == "King of the Hill"
        assert artwork.display_title({k: v for k, v in koth.items() if k != "nfo"}) == "KotH"


def test_pages_use_nfo_titles_and_descriptions(media):
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    with mock.patch.object(config, "CFG", {"sources": [{"path": media}]}), \
         mock.patch.object(webremote, "LIBRARY", lib), \
         mock.patch.object(webremote, "source_path", lambda s: s["path"]), \
         mock.patch.object(webremote, "_media_facts",
                           lambda path: {"duration": 60, "plot": "From the file's own tag."}):
        home = webremote.web_library()
        titles = {s["title"] for s in home["shows"]} | {m["title"] for m in home["movies"]}
        assert {"King of the Hill", "Office Space", "The Loose Film"} <= titles
        koth = next(s for s in home["shows"] if s["title"] == "King of the Hill")
        show = webremote.web_library_show(koth["key"])
        assert show["title"] == "King of the Hill" and show["overview"] == "Propane."
        assert show["seasons"][0]["episodes"][0]["title"] == "Pilot"
        movie = next(m for m in home["movies"] if m["title"] == "Office Space")
        assert webremote.web_library_movie(movie["key"])["overview"] == "Work."
        other = next(m for m in home["movies"] if m["title"] == "Other Film")
        detail = webremote.web_library_movie(other["key"])
        assert detail["overview"] == "From the file's own tag."
        assert "plot" not in detail["media"]


def test_tmdb_episode_names_never_replace_nfo_ones(media):
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict)
    tmdb = {"1": {"name": "TMDB one", "overview": "TMDB plot"},
            "2": {"name": "TMDB two", "overview": "TMDB plot two"}}
    with mock.patch.object(config, "CFG", {"sources": [{"path": media}]}), \
         mock.patch.object(webremote, "LIBRARY", lib), \
         mock.patch.object(webremote, "source_path", lambda s: s["path"]), \
         mock.patch.object(artwork, "tmdb_key", lambda: "k"), \
         mock.patch.object(artwork, "season_episodes", lambda key, n: tmdb):
        key = next(s["key"] for s in webremote.web_library()["shows"])
        first, second = webremote.web_library_show(key)["seasons"][0]["episodes"]
    assert (first["title"], first["overview"]) == ("Pilot", "Bobby is a boy.")
    assert (second["title"], second["overview"]) == ("TMDB two", "TMDB plot two")


def test_scan_cache_round_trip_keeps_nfo(media, tmp_path):
    cache = str(tmp_path / "scan.json")
    first = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                      load_history=dict, cache_path=cache)
    first.overview()
    again = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                      load_history=dict, cache_path=cache)
    names = {s.get("nfo_title") for s in again.overview()["shows"]}
    assert "King of the Hill" in names
    assert os.path.isfile(cache)
