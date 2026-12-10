import os
import tempfile
from unittest import mock

from vizgui import webremote, config


def test_web_browse_lists_videos_and_dirs():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "Season 1"))
        open(os.path.join(d, "ep1.mp4"), "w").close()
        open(os.path.join(d, "notes.txt"), "w").close()     # non-video -> excluded
        open(os.path.join(d, ".hidden.mkv"), "w").close()   # dotfile -> excluded
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_browse(0, "")
    assert r["ok"] is True
    names = {e["name"] for e in r["entries"]}
    assert "ep1.mp4" in names and "Season 1" in names
    assert "notes.txt" not in names and ".hidden.mkv" not in names
    assert r["up"] is None   # at the root


def test_web_browse_descends_and_has_up():
    with tempfile.TemporaryDirectory() as d:
        sub = os.path.join(d, "S1")
        os.makedirs(sub)
        open(os.path.join(sub, "a.mkv"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_browse(0, "S1")
    assert r["ok"] is True
    assert {e["name"] for e in r["entries"]} == {"a.mkv"}
    assert r["up"] == ""   # parent is the source root


def test_web_browse_traversal_blocked():
    with tempfile.TemporaryDirectory() as d:
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_browse(0, "../../../etc")
    assert r["ok"] is False


def test_web_browse_bad_source_index():
    with mock.patch.object(config, "CFG", {"sources": []}):
        assert webremote.web_browse(0, "")["ok"] is False


def test_web_path_ok_confines_to_sources():
    with tempfile.TemporaryDirectory() as d:
        inside = os.path.join(d, "ep1.mp4")
        open(inside, "w").close()
        with tempfile.TemporaryDirectory() as other:
            outside = os.path.join(other, "secret.mp4")
            open(outside, "w").close()
            with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
                assert webremote.web_path_ok(inside) is True
                assert webremote.web_path_ok(outside) is False      # outside any source
                assert webremote.web_path_ok(os.path.join(d, "nope.mp4")) is False  # not a file
                assert webremote.web_path_ok("") is False


def test_web_path_ok_blocks_traversal_out_of_source():
    with tempfile.TemporaryDirectory() as d:
        open(os.path.join(d, "ep.mp4"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            # a crafted ../ path that resolves outside the root is rejected
            assert webremote.web_path_ok(os.path.join(d, "..", "etc", "passwd")) is False


def test_web_search_recursive_file_match():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "Season 1"))
        os.makedirs(os.path.join(d, "Season 2"))
        open(os.path.join(d, "Season 1", "Alien.mkv"), "w").close()
        open(os.path.join(d, "Season 2", "aliens.mp4"), "w").close()  # case-insensitive
        open(os.path.join(d, "Season 2", "Predator.mp4"), "w").close()
        open(os.path.join(d, "Season 1", "notes.txt"), "w").close()   # not a video
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_search(0, "alien")
    assert r["ok"] is True
    # folders ("Season 1/2") don't match; the two alien videos do
    names = sorted(e["name"] for e in r["entries"])
    assert names == ["Alien.mkv", "aliens.mp4"]
    by_name = {e["name"]: e for e in r["entries"]}
    assert by_name["Alien.mkv"]["dir"] is False
    assert by_name["Alien.mkv"]["folder"] == "Season 1"
    assert by_name["Alien.mkv"]["path"].endswith("Season 1/Alien.mkv")


def test_web_search_matching_folder_collapses_contents():
    # searching a show name returns the folder, NOT every episode under it
    with tempfile.TemporaryDirectory() as d:
        show = os.path.join(d, "Family Guy", "Season 3")
        os.makedirs(show)
        for i in range(1, 6):
            open(os.path.join(show, f"Family Guy - S03E0{i}.mkv"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_search(0, "family guy")
    assert r["ok"] is True
    assert len(r["entries"]) == 1              # one folder, not 5 episodes
    e = r["entries"][0]
    assert e["dir"] is True and e["name"] == "Family Guy" and e["rel"] == "Family Guy"


def test_web_search_multiword_and_narrows():
    with tempfile.TemporaryDirectory() as d:
        show = os.path.join(d, "Family Guy", "Season 3")
        os.makedirs(show)
        open(os.path.join(show, "Family Guy - S03E05 - The Pilot.mkv"), "w").close()
        open(os.path.join(show, "Family Guy - S03E06 - Other.mkv"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_search(0, "family guy pilot")
    # the folder "Family Guy" lacks "pilot", so it is not collapsed; only the
    # episode whose path contains all three words matches
    names = [e["name"] for e in r["entries"]]
    assert names == ["Family Guy - S03E05 - The Pilot.mkv"]


def test_web_search_empty_query_returns_nothing():
    with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": "/x"}]}):
        r = webremote.web_search(0, "   ")
    assert r["ok"] is True and r["entries"] == []


def test_web_search_bad_source_index():
    with mock.patch.object(config, "CFG", {"sources": []}):
        assert webremote.web_search(0, "x")["ok"] is False


def test_web_search_truncates_at_limit():
    with tempfile.TemporaryDirectory() as d:
        for i in range(5):
            open(os.path.join(d, f"movie{i}.mp4"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_search(0, "movie", limit=3)
    assert r["ok"] is True and len(r["entries"]) == 3 and r.get("truncated") is True


def test_web_search_results_pass_path_confinement():
    # every search hit must be castable (web_path_ok must accept it)
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "sub"))
        open(os.path.join(d, "sub", "clip.mp4"), "w").close()
        with mock.patch.object(config, "CFG", {"sources": [{"name": "T", "path": d}]}):
            r = webremote.web_search(0, "clip")
            assert all(webremote.web_path_ok(e["path"]) for e in r["entries"])


def test_smb_mount_errors_do_not_expose_credentials(monkeypatch):
    from vizgui import config, webremote
    monkeypatch.setattr(config, "CFG", {"sources": [{"kind": "smb", "name": "Test",
                                                    "smb": {"password": "fake-secret"}}]})
    def fail(_):
        raise RuntimeError("mount echoed fake-secret")
    monkeypatch.setattr(webremote, "source_path", fail)
    for result in (webremote.web_browse(0, ""), webremote.web_search(0, "episode")):
        assert result == {"ok": False, "error": "Could not connect to SMB source"}
        assert "fake-secret" not in str(result)


def test_host_allowed_only_for_this_server(monkeypatch):
    monkeypatch.setattr(webremote.socket, "gethostname", lambda: "mediabox")
    monkeypatch.setitem(webremote.config.CFG, "web", {"allowed_hosts": ["tv.home.arpa"]})
    for ok in ("192.168.1.5:8950", "192.168.1.5", "[fe80::1]:8950", "localhost:8950",
               "mediabox:8950", "MediaBox.local", "mediabox.lan:8950", "tv.home.arpa", None):
        assert webremote.host_allowed(ok), ok
    for bad in ("evil.example", "evil.example:8950", "mediabox.attacker.com",
                "attacker.mediabox.com", "192.168.1.5.nip.io"):
        assert not webremote.host_allowed(bad), bad


def test_origin_must_match_host():
    assert webremote.origin_allowed(None, "10.0.0.2:8950")
    assert webremote.origin_allowed("http://10.0.0.2:8950", "10.0.0.2:8950")
    assert not webremote.origin_allowed("http://evil.example", "10.0.0.2:8950")
    assert not webremote.origin_allowed("null", "10.0.0.2:8950")


def test_path_inside_handles_filesystem_roots():
    inside = webremote.path_inside
    assert inside("/", "/") and inside("/mnt/tv/a.mkv", "/")
    assert inside("/mnt/tv/a.mkv", "/mnt/tv") and inside("/mnt/tv", "/mnt/tv")
    assert not inside("/mnt/tv2/a.mkv", "/mnt/tv")       # prefix isn't containment
    assert not inside("/mnt/a.mkv", "/mnt/tv")


def test_whole_filesystem_source_can_browse_and_cast(tmp_path):
    movie = tmp_path / "show" / "a.mp4"
    movie.parent.mkdir()
    movie.write_bytes(b"x")
    with mock.patch.object(config, "CFG", {"sources": [{"name": "All", "path": "/"}]}), \
         mock.patch.object(webremote, "source_path", return_value="/"):
        assert webremote.web_path_ok(str(movie))
        listing = webremote.web_browse(0, str(movie.parent).lstrip("/"))
    assert listing["ok"] is True
