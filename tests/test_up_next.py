"""Up Next suggests what Next would play: asked by the playing file's whole
path and answered from the order Next uses. Synthetic files and loopback only.

It used to look for the playing file's *name* in the open show, so A/S01E01
playing while B's page was open suggested B's S01E02. A test even expected a
match for /somewhere/else/S05E03.mkv; that stood in for a server on another
computer, whose paths are now handed back to it untouched instead."""
import json
import threading
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

import pytest
from PySide6.QtWidgets import QApplication

from vizgui import history, library as L, webremote
from vizgui.playback import media
from vizgui.qmlbridge.library import LibraryModel
from test_local_vlc import Steps


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def touch(root, rel, size=1):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    return str(path)


@pytest.fixture
def lib(tmp_path, monkeypatch):
    """Two shows with the same file names, a second release, a special, a
    season boundary, and loose files outside any show."""
    root = tmp_path / "media"
    p = {n: touch(root, "TV/" + r, s) for n, r, s in (
        ("a1", "Alpha/Season 1/S01E01.mkv", 1), ("a2", "Alpha/Season 1/S01E02.mkv", 5),
        ("a2b", "Alpha/Other release/S01E02.mkv", 20), ("a3", "Alpha/Season 2/S02E01.mkv", 1),
        ("a0", "Alpha/Specials/S00E01.mkv", 1),
        ("b1", "Beta/Season 1/S01E01.mkv", 1), ("b2", "Beta/Season 1/S01E02.mkv", 1))}
    p["film1"] = touch(root, "Movies/Alien.1979.mp4")
    p["film2"] = touch(root, "Movies/Brazil.1985.mp4")
    p["outside"] = touch(tmp_path, "private/S01E01.mkv")
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    library = L.Library(sources=lambda: [{"path": str(root)}], resolve=lambda s: s["path"],
                        load_history=dict, overrides=dict)
    library.scan()
    monkeypatch.setattr(L, "LIBRARY", library)
    monkeypatch.setattr(webremote, "LIBRARY", library)
    monkeypatch.setattr(webremote, "web_path_ok", lambda f: f.startswith(str(root)))
    monkeypatch.setattr(webremote.artwork, "tmdb_key", lambda: "")
    return library, p


def paths(answer):
    return [e["path"] for e in answer["episodes"]]


def walk(path, count=3):
    """Pressing Next again and again."""
    out = []
    while len(out) < count and (path := media.next_file(path)):
        out.append(path)
    return out


# ── the answer ────────────────────────────────────────────────────────────

def test_shows_with_the_same_file_names_are_told_apart(lib):
    library, p = lib
    assert paths(webremote.web_up_next(p["b1"])) == [p["b2"]]
    assert p["b2"] not in paths(webremote.web_up_next(p["a1"]))
    assert library.show_key(p["a1"]) != library.show_key(p["b1"])
    assert library.show_key("/somewhere/else/S01E01.mkv") is None


@pytest.mark.parametrize("name", ["a1", "a2", "a2b", "a3", "a0", "b1", "b2", "film1", "film2"])
def test_up_next_is_what_pressing_next_would_play(lib, name):
    _, p = lib
    assert paths(webremote.web_up_next(p[name])) == walk(p[name])


def test_releases_seasons_and_specials(lib):
    _, p = lib
    assert paths(webremote.web_up_next(p["a1"])) == [p["a2b"], p["a3"]]   # one S01E02, then S02
    assert paths(webremote.web_up_next(p["a2"])) == [p["a3"]]             # not its other release
    assert paths(webremote.web_up_next(p["a0"])) == []                    # a special isn't S01


def test_rows_carry_the_librarys_details_and_loose_files_their_name(lib):
    _, p = lib
    row = webremote.web_up_next(p["a1"])["episodes"][1]
    assert (row["season"], row["episode"]) == (2, 1)
    history.record(p["film2"], 90, 600)
    loose = webremote.web_up_next(p["film1"])["episodes"][0]
    assert (loose["label"], loose["episode"], loose["pos"]) == ("Brazil (1985)", None, 90)


@pytest.fixture
def ask(lib, monkeypatch):
    monkeypatch.setattr(webremote.access, "asker",
                        lambda token, here: {"who": "", "sure": True} if token == "t" else None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webremote._WebHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()

    def get(path, token="t"):
        req = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}/api/library/next?"
            + urllib.parse.urlencode({"path": path}), headers={"X-Viz-Token": token})
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.load(r)
    yield get
    httpd.shutdown()
    httpd.server_close()


def test_over_http_only_paired_clients_and_only_the_sources(lib, ask):
    _, p = lib
    assert paths(ask(p["a1"])) == [p["a2b"], p["a3"]]
    assert ask(p["outside"]) == {"ok": False, "error": "File is not available"}
    with pytest.raises(urllib.error.HTTPError) as refused:
        ask(p["a1"], token="wrong")
    assert refused.value.code == 401


# ── the desktop ───────────────────────────────────────────────────────────

def ep(name):
    return {"path": f"/tv/{name}", "label": name, "title": name, "season": 1, "episode": 2}


class Provider:
    def __init__(self):
        self.asked = []

    def up_next(self, path):
        self.asked.append(path)
        return {"ok": True, "episodes": [ep("after " + path)]}

    def show(self, key):
        return {"ok": True, "key": key, "title": "B", "seasons": [
            {"season": 1, "label": "Season 1", "episodes": [ep("S01E01.mkv"), ep("S01E02.mkv")]}]}

    def overview(self, refresh=False):
        return {"ok": True, "shows": [], "movies": [], "continue": [],
                "sources": [{"i": 0, "name": "nas"}, {"i": 1, "name": "usb"}]}


def desktop(provider=None):
    provider, steps = provider or Provider(), Steps()
    return LibraryModel(provider, run=steps), provider, steps


def titles(model):
    return [e["title"] for e in model.upNext]


def test_another_open_show_or_filter_changes_nothing():
    model, _, steps = desktop()
    model.playingPath = "/tv/A/S01E01.mkv"
    steps.drain()
    model.openShow("b")
    steps.drain()
    model.reload()
    steps.drain()
    model.sourceFilter = 1
    assert titles(model) == ["after /tv/A/S01E01.mkv"]


@pytest.mark.parametrize("path", [r"D:\TV\Alpha\S01E01.mkv", r"\\nas\tv\S01E01.mkv", "/tv/É/S01E01.mkv"])
def test_the_servers_path_goes_back_to_it_untouched(path):
    model, provider, steps = desktop()
    model.playingPath = path
    steps.drain()
    assert provider.asked == [path]


def test_a_late_answer_for_the_last_file_is_dropped():
    model, _, steps = desktop()
    model.playingPath = "/tv/a"
    late = steps.pending()[0]
    model.playingPath = "/tv/b"
    steps.pending()[1].finish()
    late.finish()
    assert titles(model) == ["after /tv/b"]


def test_suggestions_go_at_once_when_the_file_changes_or_stops():
    model, provider, steps = desktop()
    model.playingPath = "/tv/a"
    steps.drain()
    model.playingPath = "/tv/b"
    assert model.upNext == []                    # never A's while B plays
    model.playingPath = ""
    steps.drain()
    assert model.upNext == [] and provider.asked[-1] == "/tv/b"


def test_asked_again_after_a_rescan_and_kept_if_that_fails():
    model, provider, steps = desktop()
    model.playingPath = "/tv/a"
    steps.drain()
    model.reload()
    steps.drain()
    assert provider.asked == ["/tv/a", "/tv/a"]
    provider.up_next = lambda path: {"error": "timed out"}
    model.reload()
    steps.drain()
    assert titles(model) == ["after /tv/a"]


def test_an_older_server_gets_no_guess():
    class Older(Provider):
        def up_next(self, path):
            raise ConnectionError("404")
    model, _, steps = desktop(Older())
    model.openShow("b")
    model.playingPath = "/tv/A/S01E01.mkv"
    steps.drain()
    assert model.upNext == []
